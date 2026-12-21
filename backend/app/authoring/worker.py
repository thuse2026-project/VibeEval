"""Server-side authoring supervisor. No model credentials on the web tier."""

import logging
import os
import re
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

import docker
import httpx
from fastapi import HTTPException

from app.authoring import (
    catalog,
    compact,
    constraints,
    examples,
    exploration,
    jobs,
    observed_claims,
    prompts,
    records,
    revisions,
    source_gate,
    verification,
)
from app.authoring.agent import Agent, inputs
from app.authoring.corrections import Parts
from app.authoring.draft import Draft
from app.authoring.opencode import MODEL, RunError
from app.llm.config import LLMSettings


@dataclass(frozen=True)
class Settings:
    engine: object
    sandbox: object
    docker_url: str
    cli: str
    base: str
    llm: LLMSettings | None
    budget: jobs.Budget
    timeout: int = 600
    audit_model: str = MODEL
    effort: str = "none"
    helium: LLMSettings | None = None


def model_settings(model=MODEL):
    if model == catalog.HELIUM:
        prefix, default = "VIBEEVAL_AUTHORING_AIHUBMIX_", "https://aihubmix.com/v1"
    elif model in (MODEL, catalog.PRO):
        prefix, default = "VIBEEVAL_AUTHORING_LLM_", "https://api.deepseek.com/v1"
    else:
        raise RunError("MODEL_CONFIGURATION")
    url = os.environ.get(prefix + "BASE_URL", default).rstrip("/")
    token = os.environ.get(prefix + "API_KEY", "").strip()
    try:
        endpoint = urlsplit(url)
        port = endpoint.port
    except ValueError:
        raise RunError("MODEL_CONFIGURATION") from None
    if (
        not endpoint.hostname
        or port == 0
        or any(c.isspace() for c in url)
        or endpoint.path.endswith(("/models", "/chat/completions"))
        or endpoint.username
        or endpoint.password
        or endpoint.query
        or endpoint.fragment
        or (
            endpoint.scheme != "https"
            and not (
                endpoint.scheme == "http"
                and endpoint.hostname in ("localhost", "127.0.0.1", "::1")
            )
        )
        or not token
        or not token.isascii()
        or any(c.isspace() for c in token)
    ):
        raise RunError("MODEL_CONFIGURATION")
    return LLMSettings(url, token, model, 120, 8192)


def provider_settings():
    """Isolate a broken provider. Never silently reroute a selected model."""
    enabled = {catalog.CAPABILITIES[m].provider for m in catalog.allowed()}
    routes = {}
    for provider, model in (("deepseek", MODEL), ("aihubmix", catalog.HELIUM)):
        if provider in enabled:
            try:
                routes[provider] = model_settings(model)
            except RunError:
                logging.warning("Authoring provider unavailable: %s", provider)
    if not routes:
        raise RunError("MODEL_CONFIGURATION")
    return routes.get("deepseek"), routes.get("aihubmix")


@contextmanager
def configured():
    if not records.enabled():
        raise RunError("DISABLED")
    llm, helium = provider_settings()
    audit_model = os.getenv("VIBEEVAL_AUTHORING_AUDIT_MODEL", MODEL)
    effort = os.getenv("VIBEEVAL_AUTHORING_REASONING_EFFORT", "none")
    if audit_model not in (MODEL, catalog.PRO) or not catalog.supported(
        audit_model, effort, legacy=True
    ):
        raise RunError("MODEL_CONFIGURATION")
    base = os.getenv("VIBEEVAL_AUTHORING_BASE_IMAGE", "")
    cli = os.getenv("VIBEEVAL_AUTHORING_CLI_IMAGE", "")
    if any(not re.fullmatch("sha256:[0-9a-f]{64}", image) for image in (cli, base)):
        raise RunError("IMAGE_MISMATCH")
    url = os.getenv("SANDBOX_DOCKER_URL", "unix:///var/run/docker.sock")
    agent_url = os.getenv("VIBEEVAL_AUTHORING_DOCKER_URL", url)
    budget = jobs.Budget(
        *[
            int(os.getenv("VIBEEVAL_AUTHORING_MAX_" + name.upper(), value))
            for name, value in vars(jobs.Budget()).items()
        ]
    )
    with ExitStack() as cleanup:

        def client(endpoint):
            engine = docker.DockerClient(base_url=endpoint, timeout=50)
            cleanup.callback(engine.close)
            return engine

        yield Settings(
            client(agent_url),
            client(url),
            url,
            cli,
            base,
            llm,
            budget,
            helium=helium,
            audit_model=audit_model,
            effort=effort,
        )


def cited(refs):
    return {v["path"] for v in refs.values()}


def compose(agent):
    lease = agent.lease
    subject = agent.inputs
    data = subject.data
    if lease.action == "plan":
        plan = exploration.Plan(agent)
        proposal, receipt = agent.ask(
            "plan",
            "author",
            plan.prompt(),
            plan.validate,
            lambda row: cited(row["sources"]),
        )
        if plan.receipt:
            receipt["exploration"] = plan.receipt
        data.update(
            proposal=proposal,
            decision=None,
            kind=proposal["kind"],
            advice=None,
            document=None,
            variants={},
            plan_receipt=receipt,
        )
        data.pop("control_receipts", None)
        data.pop("question_requirements", None)
        data.pop("requested_checks", None)
        data.pop("previous_plan", None)
        data.pop("adjustment", None)
        data.pop("adjustment_receipt", None)
        data.pop("amendment_outline", None)
        data.pop("preliminary", None)
        data.pop("author_receipt", None)
        data["conversation"].append(
            dict(
                role="agent",
                text=proposal["summary"]
                + "\n"
                + proposal["suggestion"]
                + "\n"
                + proposal["question"],
            )
        )
        status = "waiting"
    else:
        pre = data["proposal"]
        decision = data["decision"]
        if prompts.legacy_check_request(data):
            # Do not replay a stale paraphrase in place of the approved topics.
            # The immutable input revision is retained. Only a new result can
            # persist the corrected interpretation.
            data.pop("adjustment", None)
            data.pop("adjustment_receipt", None)
        elif decision.get("amend") and (subject.checkpoint.get("cycle") or 1) == 1:
            adjustment = prompts.scoped_adjustment(data)
            if adjustment:
                data.pop("adjustment_receipt", None)
            else:
                adjustment, receipt = agent.ask(
                    "adjustment",
                    "planner",
                    prompts.adjustment_prompt(data),
                    lambda row: prompts.adjustment(data, row),
                    lambda row: cited(pre["sources"]),
                )
                data["adjustment_receipt"] = receipt
            data["adjustment"] = adjustment

        def assess(step, prompt):
            return agent.ask(
                step,
                step,
                prompt,
                lambda row: prompts.review(
                    row, data["kind"], pre["sources"], "preliminary", data=data
                ),
                lambda row: cited({k: pre["sources"][k] for k in row["refs"]}),
            )

        approved = subject.checkpoint.get("approved_brief")
        if approved and data.get("adjustment"):
            approved = {**approved, "adjustment": data["adjustment"]}
        target = (
            approved["decision"].get("question")
            if approved
            else subject.checkpoint.get("question")
        )
        if compact.enabled(data):
            lease.step("preflight")
            review, receipt = compact.preflight(data, subject.files), None
        else:
            brief = prompts.review_prompt(
                approved or data, "preliminary", question=target
            )
            review, receipt = assess("preliminary", brief)
        resolved = None
        if review["verdict"] == "需核实" and subject.checkpoint.get("auto_repair"):
            # One independent attempt to resolve factual questions. It cannot
            # authorize a different brief or override an examiner decision.
            lease.save(initial_review=dict(review=review, receipt=receipt))
            follow = prompts.review_prompt(
                approved or data,
                "preliminary",
                question=target,
                doubts=review["issues"],
            )
            review, second = assess("clarify", follow)
            if receipt["session_hash"] == second["session_hash"]:
                raise RunError("REVIEW_REQUIRED")
            receipt = second
            resolved = review["conclusion"]
        data["preliminary"] = dict(
            **review, receipt=receipt, decision=data["decision"]["id"]
        )
        if review["verdict"] != "通过":
            data.update(advice=review)
            data["conversation"].append(
                dict(
                    role="reviewer",
                    text="\n".join([review["conclusion"], *review["issues"]]),
                )
            )
            status = "blocked"
        else:
            question = subject.checkpoint.get("question")
            targets = subject.checkpoint.get("questions")
            controls = None
            tests = None
            issues = subject.checkpoint.get("revision_issues", [])
            notes = subject.checkpoint.get("feedback_for_revision")
            if not issues and (data.get("advice") or {}).get("verdict") != "需考官决定":
                notes = notes or data.get("advice")
            if resolved:
                notes = {**(notes or {}), "source_clarification": resolved}
            editorial = revisions.applicable(data, notes, subject.checkpoint)
            repair_probes = (
                revisions.repair_probes(data, notes, question) if editorial else {}
            )
            if repair_probes and approved:
                for key, message in constraints.comparison_conflicts(
                    approved, data["document"]
                ).items():
                    if key in repair_probes:
                        repair_probes[key]["required"] = message
                        repair_probes[key]["original_programs"] = [
                            c["python"]
                            for c in approved["document"]["questions"][
                                int(key[1:]) - 1
                            ]["checks"]
                            if "python" in c
                        ]
            numbers = (
                sorted(int(k[1:]) for k in repair_probes)
                if editorial
                else examples.targets(data, subject.checkpoint)
            )
            if repair_probes and revisions.has_fixed_evidence(
                agent, notes, repair_probes
            ):
                # Only keep the bound input. As for every editorial edit,
                # formal validation will check both text and behavior again.
                prepared = data["preparation"]
                lease.step("reuse_inputs")
            elif numbers:
                prepared = examples.prepare(
                    agent, numbers, review=repair_probes or None
                )
            else:
                prepared = None
            if prepared and (notes or {}).get("stage", "").startswith(
                ("draft", "examples")
            ):
                # Keep the diagnostics separate from editorial decisions. The
                # previous failure is not authority to change checked examples.
                notes = {
                    **(data.get("advice") or {}),
                    "technical": notes.get("issues", []),
                }
            if not question and data["kind"] in ("feature_extension", "bug_fix"):
                tests, tests_receipt = agent.ask(
                    "design_tests",
                    "author",
                    prompts.code_tests_prompt(data, notes),
                    lambda row: prompts.code_tests(subject.files, row),
                )
                variants, edits_receipt = agent.ask(
                    "solutions",
                    "author",
                    prompts.code_edits_prompt(data, tests, notes),
                    lambda row: prompts.code_edits(
                        data, subject.files, subject.reference, row
                    ),
                    lambda row: (
                        set(row["partial"])
                        | (set() if subject.reference else set(row["reference"]))
                    ),
                )
                controls = tests, variants
                data["control_receipts"] = dict(
                    tests=tests_receipt, edits=edits_receipt
                )

            def prepare(row):
                if editorial:
                    edited = revisions.reviewed_patch(
                        data, subject.files, row, question, notes, prepared=prepared
                    )
                    problems = observed_claims.proposal_conflicts(edited[0], prepared)
                    if problems:
                        raise Parts(problems, {k: (k,) for k in problems})
                    return edited
                raw = row
                row = prompts.question_patch(raw, question)
                if prepared:
                    prefix = ()
                    if row is not raw:
                        prefix = (
                            ("questions", 0)
                            if "questions" in raw
                            else (f"q{question}",)
                        )
                    examples.attach(row, prepared, question, prefix=prefix)
                if targets:
                    document, variants = prompts.measured_patches(
                        data, subject.files, targets, row, issues
                    )
                else:
                    document, variants = prompts.material(
                        data,
                        subject.files,
                        subject.reference,
                        question,
                        row,
                        controls=controls,
                        observed=verification.repair_values(issues, question),
                    )
                verification.require_correction(document, issues, question)
                problems = observed_claims.proposal_conflicts(document, prepared)
                if problems:
                    if question and row is raw:
                        raise ValueError(" ".join(problems.values()))
                    raise Parts(
                        problems,
                        {
                            k: prefix if question else ("questions", int(k[1:]) - 1)
                            for k in problems
                        },
                    )
                return document, variants

            result, receipt = agent.ask(
                "draft",
                "author",
                (
                    revisions.request(data, notes, question, prepared=prepared)
                    if editorial
                    else prompts.draft_prompt(
                        data,
                        question,
                        notes,
                        tests=tests,
                        targets=targets,
                        prepared=prepared,
                    )
                ),
                prepare,
                lambda row: cited(row[0]["sources"]),
            )
            previous = data.pop("preparation", None)
            if (
                previous
                and examples.matches(previous, Draft.model_validate(result[0]), agent)
                and not prepared
            ):
                # Unchanged, still-bound operations keep their original
                # expectations and source trace. Validation checks reuse separately.
                prepared = previous
            if editorial and result[2]:
                receipt["review_responses"] = result[2]
            if prepared:
                data["preparation"] = prepared
            data.update(
                document=result[0],
                variants=result[1],
                author_receipt=receipt,
                advice=None,
            )
            data["conversation"].append(
                dict(
                    role="agent",
                    text="已按确认的方案完成草稿。请核对分阶段题面和私有判分材料，再启动验证。",
                )
            )
            status = "draft"
    automatic = bool(subject.checkpoint.get("auto_repair"))
    if automatic and status == "draft":
        data["conversation"][-1]["text"] = (
            "草稿已完成，正在验证。"
            if subject.checkpoint["cycle"] == 1
            else "已根据审核反馈修订，正在复验。"
        )
    with lease.transaction() as (db, job, draft):
        draft.session = agent.sessions.get("author", {})
        records.save_revision(
            db,
            draft,
            data,
            status,
            "auto" if subject.checkpoint.get("parent") else lease.action,
            write_key="result_" + lease.id,
        )
        lease.complete(db, job)
        if automatic and status == "draft":
            records.follow_up(db, draft, job, "validate")


def process(lease, cfg):
    if not records.enabled():
        raise RunError("DISABLED")
    if lease.attempt > 3:
        raise RunError("INTERRUPTED")
    material = inputs(lease)
    if lease.action in ("plan", "draft"):
        agent = Agent(lease, cfg, material)
        source_gate.check(agent)
        compose(agent)
    elif lease.action == "discuss":
        from app.authoring.dialogue import discuss

        discuss(Agent(lease, cfg, material))
    elif lease.action == "validate":
        from app.authoring.validation import validate

        validate(Agent(lease, cfg, material))
    elif lease.action == "release":
        from app.authoring.publication import release

        release(lease, cfg, material)
    else:
        raise RunError("ACTION")


def work(factory, cfg, *, diagnostic=None):
    lease = jobs.claim(factory, cfg.budget)
    if lease is None:
        return False
    try:
        with lease.keep_alive():
            try:
                process(lease, cfg)
            except jobs.Stale:
                raise
            except Exception as error:
                if diagnostic:
                    diagnostic(error)
                code = "WORKER"
                feedback = None
                if isinstance(error, RunError):
                    code = error.code
                    if isinstance(error, jobs.Rejected):
                        feedback = error.feedback
                elif isinstance(error, httpx.HTTPError):
                    code = "MODEL_UNAVAILABLE"
                elif isinstance(error, docker.errors.DockerException):
                    code = "RUNTIME"
                elif isinstance(error, HTTPException):
                    code = "MATERIALS"
                    if (
                        isinstance(error.detail, str)
                        and len(error.detail) <= 400
                        and records.sources.visible_text(error.detail)
                    ):
                        feedback = error.detail
                elif isinstance(error, ValueError) and lease.action == "validate":
                    code = "MATERIALS"
                    feedback = (
                        "材料、测试或评分项与当前环境不匹配，请核对源码范围与分值。"
                    )
                lease.fail(code, feedback, repair=isinstance(error, jobs.Rejected))
    except jobs.Stale:
        pass
    return True
