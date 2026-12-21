"""A single scoped OpenCode turn per typed proposal. No model authority over DB state."""

import json
import re
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from pydantic import ValidationError

from app.authoring import (
    catalog,
    delivery,
    native,
    opencode,
    probe_tool,
    prompts,
    records,
    sources,
    verification,
)
from app.authoring.corrections import DraftParts, Parts, TitlePart
from app.authoring.images import files_hash
from app.authoring.jobs import Rejected
from app.authoring.opencode import RunError
from app.authoring.skill import KIT_FILES, skill_digest
from app.db.models import AuthoringRun
from app.exam_flow.types import digest


@dataclass
class Inputs:
    data: dict
    files: dict
    reference: dict
    session: dict
    checkpoint: dict
    inventory: tuple[str, ...] = ()

    @property
    def source(self):
        scope = self.data["scope"]
        return dict(
            repository=scope["repository"],
            commit=scope["version"],
            files=files_hash(self.files),
        )


def inputs(lease):
    with lease.transaction() as (db, job, draft):
        data = records.get_snapshot(db, draft)
        if data["skill"] != skill_digest():
            raise RunError("SKILL_MISMATCH")
        scope = data["scope"]
        source = records.source_for(db, lease.owner, scope["id"])
        files = sources.selected(source, scope["files"])
        if (
            source.version != scope["version"]
            or source.repository != scope["repository"]
            or source.manifest["sha256"] != scope["sha256"]
            or digest(files_hash(files)) != scope["selected_hash"]
        ):
            raise RunError("SOURCE_DIGEST")
        reference = {}
        if scope["reference"]:
            other = records.source_for(db, lease.owner, scope["reference"]["id"])
            if sources.summary(other) != scope["reference"]:
                raise RunError("SOURCE_DIGEST")
            reference = sources.selected(other, scope["writable"])
        checkpoint = deepcopy(job.checkpoint)
        if lease.action == "plan" and data.get("probe_protocol") in native.PROTOCOLS:
            # A failed feasibility probe does not invalidate the author's
            # original outline. Reparse and run it, never import a verdict.
            previous = db.scalar(
                records.recent_runs(lease.task)
                .where(
                    AuthoringRun.item_key == lease.item,
                    AuthoringRun.creator == lease.owner,
                    AuthoringRun.action == "plan",
                    AuthoringRun.status == "failed",
                    AuthoringRun.error_code == "PROPOSAL_FORMAT",
                    AuthoringRun.revision == lease.revision,
                    AuthoringRun.digest == lease.digest,
                )
                .limit(1)
            )
            if previous:
                trace = previous.checkpoint.get("turns", {}).get("plan") or {}
                if trace.get("result") and trace.get("session"):
                    checkpoint["prior_plan"] = trace
        if (
            lease.action in ("draft", "validate")
            and data.get("document")
            and data["kind"] in ("repository_understanding", "code_review")
            and (data.get("proposal") or {}).get("outline")
        ):
            # Only the image seal crosses a revision here. Source, runtime,
            # observations and editorial decisions have separate gates.
            last_check = db.scalar(
                records.recent_runs(lease.task)
                .where(
                    AuthoringRun.item_key == lease.item,
                    AuthoringRun.creator == lease.owner,
                    AuthoringRun.action == "validate",
                    AuthoringRun.status == "done",
                    AuthoringRun.revision <= lease.revision,
                )
                .limit(1)
            )
            if last_check and last_check.checkpoint.get("image_binding"):
                checkpoint["previous_image"] = last_check.checkpoint["image_binding"]
        if checkpoint.get("resumed_from"):
            # Check the worker's current allowance before creating sandboxes.
            # No reservation or account reset here. The relay still applies
            # the full charge when it knows the size of the actual request.
            lease.capacity(db, 1, 1)
        if lease.action == "discuss":
            from app.authoring.dialogue import context

            checkpoint["conversation_context"] = context(db, draft)
        if (lease.action == "draft" and (checkpoint.get("cycle") or 0) > 1) or (
            lease.action == "validate" and (data.get("decision") or {}).get("question")
        ):
            approved = (data.get("decision") or {}).get("approved_revision")
            if approved:
                prior = records.get_snapshot(db, draft, approved)
                if all(
                    prior.get(k) == data.get(k)
                    for k in (
                        "decision",
                        "scope",
                        "kind",
                        "proposal",
                        "goal",
                        "skill",
                        "original",
                    )
                ) and prompts.requirements(prior) == prompts.requirements(data):
                    checkpoint["approved_brief"] = prior
        if lease.action == "draft" and checkpoint.get("resumed_from"):
            # Stay within this explicit resume chain, including failed retries
            # that never made it past the first model request.
            parent = checkpoint["resumed_from"]
            for _ in range(12):
                prior = db.get(AuthoringRun, parent)
                if not (
                    prior
                    and prior.creator == lease.owner
                    and prior.task_id == lease.task
                    and prior.item_key == lease.item
                    and prior.revision == lease.revision
                    and prior.digest == lease.digest
                    and prior.action == "draft"
                    and records.resumable(prior)
                    and prior.checkpoint.get("profile") == checkpoint.get("profile")
                    and prior.checkpoint.get("question") == checkpoint.get("question")
                    and prior.checkpoint.get("questions") == checkpoint.get("questions")
                ):
                    break
                turns = prior.checkpoint.get("turns", {})
                if prior.checkpoint.get("partial_examples"):
                    checkpoint.setdefault(
                        "prior_partial_examples", prior.checkpoint["partial_examples"]
                    )
                    if prior.error_code == "PROBE_INCOMPLETE":
                        checkpoint.setdefault(
                            "prior_failed_probes",
                            dict(
                                job=prior.id,
                                turns={
                                    k: v
                                    for k, v in turns.items()
                                    if k.startswith("examples")
                                },
                            ),
                        )
                if prior.checkpoint.get("tested_examples"):
                    checkpoint.setdefault(
                        "prior_tested_examples", prior.checkpoint["tested_examples"]
                    )
                if (
                    prior.error_code == "PROPOSAL_FORMAT"
                    and prior.step.startswith("draft")
                    and prior.checkpoint.get("example_digest")
                    and turns.get("draft", {}).get("result")
                ):
                    checkpoint.setdefault(
                        "prior_draft",
                        {
                            "job": prior.id,
                            "turns": [
                                turns[k]
                                for k in (
                                    "draft",
                                    "draft_repair",
                                    "draft_repair_repair",
                                )
                                if k in turns
                            ],
                        },
                    )
                update = turns.get("adjustment", {})
                if (
                    update.get("result")
                    and "adjustment_repair" not in turns
                    and (
                        "preliminary" in turns
                        or "examples" in turns
                        or "draft" in turns
                    )
                ):
                    checkpoint.setdefault("prior_adjustment", update)
                if (
                    "examples" in turns
                    and turns.get("examples", {}).get("result")
                    and "examples_repair" not in turns
                    and "draft" in turns
                ):
                    checkpoint.setdefault("prior_examples", turns["examples"])
                trace = turns.get("preliminary", {})
                if trace.get("result"):
                    if (
                        "draft" in turns
                        or "examples" in turns
                        or "design_tests" in turns
                    ) and "clarify" not in turns:
                        repaired = turns.get("preliminary_repair")
                        if not repaired:
                            checkpoint["prior_preliminary"] = trace
                        elif (
                            repaired.get("result")
                            and repaired.get("role")
                            == trace.get("role")
                            == "preliminary"
                            and repaired.get("scope") == trace.get("scope")
                            and repaired.get("session") == trace.get("session")
                        ):
                            # The approval was reached on a repaired reply.
                            # Keep the original request binding and all reads.
                            # Both the outcome and evidence are checked again.
                            checkpoint["prior_preliminary"] = {
                                **trace,
                                "result": repaired["result"],
                                "tools": trace["tools"] + repaired["tools"],
                            }
                    break
                parent = prior.checkpoint.get("resumed_from")
                if not parent:
                    break
        grading_parent = None
        if lease.action == "validate":
            previous = db.scalar(
                records.recent_runs(lease.task)
                .where(
                    AuthoringRun.creator == lease.owner,
                    AuthoringRun.item_key == lease.item,
                    AuthoringRun.action == "validate",
                    AuthoringRun.status.in_(("failed", "paused", "done")),
                    AuthoringRun.checkpoint["solve_read"].is_not(None),
                )
                .limit(1)
            )
            if previous:
                # Validation reconstructs and compares the exact prompts, model,
                # source, skill, read receipts and typed outputs before reuse.
                cached = previous.checkpoint
                decision = data.get("decision") or {}
                if (
                    previous.status == "done"
                    and previous.revision == lease.revision - 2
                    and decision.get("marks_only")
                    and decision.get("approved_revision") == lease.revision - 1
                    and checkpoint.get("cycle") == 1
                    and cached.get("blind")
                ):
                    # An examiner edit creates two revisions. The intermediate
                    # approval must still hold the exact previously read draft.
                    prior = records.get_snapshot(db, draft, previous.revision)
                    approved = records.get_snapshot(db, draft, lease.revision - 1)
                    if digest(prior) == previous.digest and same_grading_inputs(
                        prior, approved, data
                    ):
                        grading_parent = previous
                group = previous.step.partition("_repair")[0]
                resuming = (
                    checkpoint.get("resumed_from") == previous.id
                    and cached.get("profile") == checkpoint.get("profile")
                    and previous.revision == lease.revision
                    and previous.digest == lease.digest
                    and records.resumable(previous)
                )
                if resuming and cached.get("pending_audit"):
                    checkpoint.setdefault("pending_audit", cached["pending_audit"])
                if (
                    resuming
                    and previous.error_code == "PROPOSAL_FORMAT"
                    and audit_role(group)
                ):
                    # Unsealed text can supply objections, never an approval.
                    checkpoint["interrupted_audit"] = dict(
                        group=group,
                        attempts=[
                            cached.get("turns", {}).get(group + "_repair" * index)
                            for index in range(previous.step.count("_repair") + 1)
                        ],
                        observations=cached.get("observations"),
                        solve=cached["solve_read"]["result"],
                    )
                checkpoint["prior_evidence"] = {
                    "job": previous.id,
                    "solve": cached["solve_read"],
                }
                if previous.error_code != "CONTRAST":
                    for key, entry in cached.items():
                        if key.endswith("_read") and audit_role(key[:-5]):
                            checkpoint["prior_evidence"][key[:-5]] = entry
        if lease.action == "validate" and "blind" not in checkpoint.get("turns", {}):
            previous = db.scalar(
                records.recent_runs(lease.task)
                .where(
                    AuthoringRun.creator == lease.owner,
                    AuthoringRun.item_key == lease.item,
                    AuthoringRun.revision == lease.revision,
                    AuthoringRun.digest == lease.digest,
                    AuthoringRun.action == "validate",
                    AuthoringRun.status.in_(("failed", "paused", "done")),
                    AuthoringRun.checkpoint["blind"].is_not(None),
                )
                .limit(1)
            )
            if not previous and grading_parent:
                previous = grading_parent
            if (
                not previous
                and (checkpoint.get("cycle") or 0) > 1
                and draft.revision > 1
            ):
                # An editorial change may keep the exact same anonymous
                # prediction prompt. Restrict reuse to the same decision,
                # source and identical checks. Actual runs and final review
                # are always fresh, with independent sessions.
                prior = records.get_snapshot(db, draft, draft.revision - 1)
                if same_prediction_inputs(prior, data):
                    previous = db.scalar(
                        records.recent_runs(lease.task)
                        .where(
                            AuthoringRun.creator == lease.owner,
                            AuthoringRun.item_key == lease.item,
                            AuthoringRun.revision == draft.revision - 1,
                            AuthoringRun.digest == digest(prior),
                            AuthoringRun.action == "validate",
                            AuthoringRun.status == "done",
                            AuthoringRun.checkpoint["blind"].is_not(None),
                        )
                        .limit(1)
                    )
            if previous:
                checkpoint["prior_blind"] = {
                    "job": previous.id,
                    "receipt": previous.checkpoint["blind"],
                    "predictions": previous.checkpoint.get("predictions"),
                }
                if (
                    checkpoint.get("resumed_from") == previous.id
                    and previous.revision == lease.revision
                    and previous.digest == lease.digest
                    and previous.error_code == "PROPOSAL_FORMAT"
                    and previous.step.startswith("reconcile")
                    and records.resumable(previous)
                ):
                    turns = previous.checkpoint.get("turns", {})
                    checkpoint["prior_resolution"] = {
                        "job": previous.id,
                        "image": previous.checkpoint.get("image"),
                        "transcripts": [
                            turns[key]
                            for key in (
                                "reconcile",
                                "reconcile_repair",
                                "reconcile_repair_repair",
                            )
                            if key in turns
                        ],
                    }
                # The reconciliation decides only the anonymous operations.
                # An automatic editorial child has already passed the exact
                # check/decision/source comparison above. Replay still needs
                # the same prompt, image and model and two new measurements.
                editorial = previous.status == "done" and (
                    previous is grading_parent
                    or (
                        previous.revision == lease.revision - 1
                        and (checkpoint.get("cycle") or 0) > 1
                    )
                )
                if (
                    editorial
                    or (
                        checkpoint.get("resumed_from") == previous.id
                        and previous.revision == lease.revision
                        and previous.digest == lease.digest
                        and previous.step.startswith(("solve", "audit", "final"))
                        and records.resumable(previous)
                    )
                ) and previous.checkpoint.get("reconciliation_receipt"):
                    checkpoint["prior_resolution"] = {
                        "job": previous.id,
                        "image": previous.checkpoint.get("image"),
                        "receipt": previous.checkpoint["reconciliation_receipt"],
                        "findings": previous.checkpoint.get("reconciliation"),
                    }
        session = (
            {}
            if checkpoint.get("cycle") or lease.action in ("discuss", "plan")
            else deepcopy(draft.session)
        )
        if (
            lease.action == "draft"
            and data.get("document")
            and not (
                data.get("decision", {}).get("replanned")
                and checkpoint.get("cycle") == 1
            )
        ):
            target = checkpoint.get("question")
            targets = checkpoint.get("questions")
            issues = [
                issue
                for issue in records.validation_issues(db, draft, data)
                if (not target or issue["question"] == target)
                and (not targets or issue["question"] in targets)
            ]
            if issues:
                # The accepted brief, decision, document and recent messages are
                # already in the prompt. Do not replay earlier, disproved answers.
                session = {}
                checkpoint["revision_issues"] = issues
                checkpoint["feedback_for_revision"] = {
                    "stage": "observe",
                    "issues": [issue["message"] for issue in issues],
                    "observed": {
                        key: values
                        for number in (targets or [target])
                        for key, values in verification.repair_values(
                            issues, number
                        ).items()
                    },
                }
        return Inputs(
            data, files, reference, session, checkpoint, tuple(source.manifest["files"])
        )


def same_prediction_inputs(prior, data):
    def checks(snapshot):
        document = snapshot.get("document") or {}
        return [q.get("checks") for q in document.get("questions", [])]

    return (
        all(
            prior.get(k) == data.get(k) and data.get(k)
            for k in ("skill", "kind", "decision", "scope")
        )
        and any(checks(data))
        and digest(checks(prior)) == digest(checks(data))
    )


def same_grading_inputs(prior, approved, current):
    """Limit cross-decision prediction reuse to one private grading edit."""
    decision = current.get("decision") or {}
    index = decision.get("question")
    if (
        not decision.get("marks_only")
        or type(index) is not int
        or not same_prediction_inputs(approved, current)
    ):
        return False
    keys = (
        "document",
        "kind",
        "skill",
        "scope",
        "proposal",
        "goal",
        "original",
        "variants",
        "author_receipt",
    )
    if any(digest(prior.get(k)) != digest(approved.get(k)) for k in keys):
        return False
    doc = deepcopy(prior["document"])
    edited = current["document"]
    if not 1 <= index <= len(doc["questions"]):
        return False
    # No other text or metadata can change except the derived rubric index.
    for field in ("marks", "reference"):
        doc["questions"][index - 1][field] = edited["questions"][index - 1][field]
    if doc.get("kind") == "repository_understanding" and "U3" in doc["fields"]:
        doc["fields"]["U3"] = edited["fields"]["U3"]
    return digest(doc) == digest(edited)


def tool_name(action, target, files):
    if action == "skill" and target == opencode.NAME:
        return action, target
    if action == "read":
        clean = PurePosixPath(target).as_posix().removeprefix("/job/")
        if (
            clean == "source.json"
            or (clean.startswith("repository/") and clean[11:] in files)
            or clean in {".agents/skills/" + opencode.NAME + "/" + f for f in KIT_FILES}
        ):
            return action, clean
    return None


def missing_tools(trace, refs=()):
    """Collect concurrent omissions before spending a bounded repair turn."""
    targets = {entry[1] for entry in trace if entry[0] == "read"}
    required = {
        "source.json",
        *(".agents/skills/" + opencode.NAME + "/" + name for name in KIT_FILES[1:4]),
    }
    required.update("repository/" + path for path in refs)
    needs = []
    if not any(tuple(entry) == ("skill", opencode.NAME) for entry in trace):
        needs.append(f"命题规范未加载，请实际调用 skill 加载 {opencode.NAME}")
    if not required <= targets:
        needs.append(
            "请实际调用 read 读取 "
            + "、".join("/job/" + path for path in sorted(required - targets)[:12])
        )
    if not refs and not any(name.startswith("repository/") for name in targets):
        needs.append("必须用 read 核对 /job/repository/ 下的实际仓库源码")
    return "。".join(needs)


def require_tools(trace, refs=()):
    if needs := missing_tools(trace, tuple(refs)):
        raise ValueError(needs)


def repair_note(error):
    if isinstance(error, ValidationError):
        notes = []
        for err in error.errors(include_input=False, include_context=False)[:6]:
            loc = ".".join(
                str(key) for key in err["loc"] if re.fullmatch(r"[\w-]{1,48}", str(key))
            )
            msg = err["msg"].removeprefix("Value error, ")
            if err["type"] == "string_pattern_mismatch":
                if loc.endswith(".target"):
                    msg = "只支持 模块.函数、$实例.方法（只允许一个点，不得访问属性链）或允许的内置操作。先存储对象，再调用公开方法。"
                elif loc.endswith(".key"):
                    msg = "键请使用小写英文字母开头的简短英文名，可含数字、下划线，不超过 48 位"
                else:
                    msg = "请检查文本、变量命名和长度，使用简短英文标识符"
            notes.append(loc + " " + msg[:180])
        return "。".join(notes)
    if isinstance(error, json.JSONDecodeError):
        return (
            f"第 {error.lineno} 行第 {error.colno} 列 JSON 不完整或转义无效。"
            "请用 JSON 双引号与 null、true、false，不要写 Python 的 None、True、False。"
        )
    if isinstance(error, KeyError) and re.fullmatch(
        r"[a-zA-Z_]{1,40}", str(error.args[0])
    ):
        return "缺少字段 " + str(error.args[0])
    if isinstance(error, Parts) and sources.visible_text(str(error)):
        return str(error)[:1800]
    if isinstance(error, ValueError) and sources.visible_text(str(error)):
        return str(error)[:400]
    return "返回内容不符合本轮 JSON 契约"


def recovered_draft(
    prior,
    prompt,
    validate,
    references,
    *,
    effort="none",
    model=opencode.MODEL,
    attachment=None,
    paths=(),
):
    """Replay a rejected draft and its last metadata supplement, never a review.

    Only for the same scoped resume chain, after rerunning the actual examples.
    Any change to the prompt (including measurements) invalidates this path.
    A failed replay simply falls back to the normal bounded writing turn.
    """
    try:
        turns = prior["turns"]
        first = turns[0]
        if (
            first["request"] != digest(prompt)
            or not first["scope"]
            or not first["session"]
            or not prior["job"]
            or not 1 <= len(turns) <= 3
            or any(
                t["role"] != "author"
                or t.get("model", opencode.MODEL) != model
                or t.get("effort", "none") != effort
                or t["scope"] != first["scope"]
                or t["session"] != first["session"]
                or not t["result"]
                for t in turns
            )
        ):
            return None
        row = prompts.parse(first["result"], drafting=True)
        if len(turns) > 1:
            try:
                validate(deepcopy(row))
            except DraftParts as missing:
                # Never select a superseded answer in preference to the last.
                row = missing.apply(row, prompts.parse(turns[-1]["result"]))
            else:
                # A scoped reply may have been rejected only because its
                # citation keys overlapped the original draft. Use the latest
                # text with an exact, unambiguous rename, then revalidate it.
                if len(turns) != 2:
                    return None
                row = prompts.relink_revision(row, prompts.parse(turns[-1]["result"]))
        result = validate(deepcopy(row))
        tools = [read for turn in turns for read in turn["tools"]]
        if attachment:
            if not prompt.startswith(delivery.PREFIX) or not set(
                references(result)
            ) <= set(paths):
                return None
        else:
            require_tools(tools, references(result))
        return result, dict(
            **({"delivery": attachment} if attachment else {}),
            model=model,
            effort=effort,
            input_hash=first["request"],
            output_hash=digest(result),
            session_hash=digest([first["scope"], first["session"]]),
            tools=tools,
            reused_from=prior["job"],
        )
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        return None


def audit_role(role):
    return bool(re.fullmatch(r"audit[2-5]?", role))


def all_inputs_read(events, files):
    if any(len(v) > 16000 or v.count(b"\n") > 900 for v in files.values()):
        return False
    try:
        require_tools(
            [
                item
                for name, target in events
                if (item := tool_name(name, target, files))
            ],
            files,
        )
    except ValueError:
        return False
    return True


def result_frame(request):
    return "VIBEVAL_RESULT_" + request[:16]


def framed_object(raw, marker):
    """Accept a unique, explicit result boundary, never search for a JSON suffix."""
    if marker not in raw:
        return raw
    prefix, _, payload = raw.partition(marker)
    if (
        marker in payload
        or not payload.startswith(("\n", "\r\n"))
        or (prefix and not prefix.endswith(("\n", ".", "。")))
        or any(char in prefix for char in "{}")
        or any(line.lstrip().startswith("[") for line in prefix.splitlines())
        or "VIBEVAL_RESULT_" in prefix
    ):
        return raw  # The ordinary strict parser rejects ambiguous envelopes.
    return payload.strip()


def effort_of(member):
    # Older local sessions and receipts predate configurable thinking.
    return vars(member).get("effort", "none")


class Agent:
    effort = "none"

    def __init__(self, lease, settings, material):
        self.lease = lease
        self.cfg = settings
        self.profile = material.checkpoint.get("profile")
        if self.profile:
            if not catalog.permitted(self.profile):
                raise RunError("MODEL_CONFIGURATION")
            self.effort = self.profile["effort"]
        else:
            self.effort = effort_of(settings) if settings is not None else "none"
        self.inputs = material
        self.source = material.source
        self.files = {p: v.encode() for p, v in material.files.items()}
        self.journal = deepcopy(material.checkpoint.get("turns", {}))
        self.sessions = {}
        self.signatures = {}
        if material.session and material.session.get("model") != catalog.HELIUM:
            self.sessions["author"] = material.session

    def model_for(self, role):
        if self.profile:
            review = audit_role(role) or role in ("reconcile", "preliminary", "final")
            return self.profile["audit_model" if review else "model"]
        return (
            self.cfg.audit_model
            if audit_role(role) or role == "reconcile"
            else opencode.MODEL
        )

    def turn(self, step, role, prompt, *, format_only=False, inline=False):
        lease = self.lease
        model = self.model_for(role)
        if model not in catalog.allowed() or not catalog.supported(
            model, self.effort, legacy=not self.profile
        ):
            raise RunError("MODEL_CONFIGURATION")
        request = digest(prompt)
        trace = self.journal.setdefault(
            step, dict(request=request, model=model, role=role, effort=self.effort)
        )
        if (
            trace["request"] != request
            or trace.get("model", opencode.MODEL) != model
            or trace.get("effort", "none") != self.effort
            or trace.get("role", role) != role
        ):
            raise RunError("CHECKPOINT_MISMATCH")
        fresh = inline and step in delivery.STEPS
        previous = {} if fresh else self.sessions.get(role, {})
        if (
            previous.get("model", opencode.MODEL) != model
            or previous.get("effort", "none") != self.effort
        ):
            previous = {}
        profile = dict(model=model, effort=self.effort)
        scope = previous.get("scope") or digest(
            [lease.owner, lease.task, lease.item, lease.id, role, model, self.effort]
            + ([step] if fresh else [])
        )
        scope = trace.get("scope", scope)
        session = trace.get("session") or previous.get("session")
        if session:
            self.sessions[role] = dict(scope=scope, session=session, **profile)
        if trace.get("result"):
            return trace
        recover = bool(trace.get("session"))
        lease.step(step, recover=recover, resume=bool(session), **profile)
        key = digest([lease.id, step])
        frame = result_frame(request) if role == "reconcile" else None
        if frame:
            prompt += (
                "\n最终交付格式：先单独写一行 "
                + frame
                + " ，下一行直接开始唯一 JSON 对象。不要输出其他文字。"
            )

        def note(row):
            if row["event"] == "session":
                trace.update(session=row["session"], scope=scope, role=role)
                lease.save(turns=self.journal)
            elif row["event"] == "tool":
                info = tool_name(row["tool"], row["target"], self.files)
                if info:
                    with lease.transaction() as (db, job, _):
                        lease.record(
                            db,
                            job,
                            "tool",
                            dict(step=step, tool=info[0], target=info[1]),
                        )

        def completed(events):
            if not all_inputs_read(events, self.files):
                return False
            trace["structured_delivery"] = True
            return True

        if lease.attempt > 1:
            opencode.reap(self.cfg.engine, self.cfg.cli, scope, self.source)
        llm = self.cfg.helium if model == catalog.HELIUM else self.cfg.llm
        if not llm or (model == catalog.HELIUM and llm.model != model):
            raise RunError("MODEL_CONFIGURATION")
        answer = opencode.run_turn(
            self.cfg.engine,
            self.cfg.cli,
            replace(llm, model=model),
            scope=scope,
            files=self.files,
            source=self.source,
            prompt=prompt,
            key=key,
            session=session,
            recover=recover,
            notify=note,
            check=lease.check,
            reserve=lambda size, limit: lease.reserve(size, limit, **profile),
            effort=self.effort,
            usage=lease.meter,
            timeout=self.cfg.timeout,
            **(
                {"signatures": self.signatures.setdefault(scope, {})}
                if model == catalog.HELIUM
                else {}
            ),
            # All selected source bytes are already delivered in inline mode.
            complete=(
                (lambda _: True)
                if inline
                else completed if format_only and audit_role(role) else None
            ),
        )
        if not sources.visible_text(answer.text) or len(answer.text) > 100000:
            raise RunError("UNSAFE_OUTPUT")
        self.sessions[role] = dict(scope=scope, session=answer.session, **profile)
        trace.update(
            result=framed_object(answer.text, frame) if frame else answer.text,
            tools=[
                list(t) for a, b in answer.tools if (t := tool_name(a, b, self.files))
            ],
        )
        lease.save(turns=self.journal)
        return trace

    def ask(self, step, role, prompt, validate, references=lambda value: ()):
        prompt, attachment = delivery.prepare(self.inputs, step, prompt)
        experiment = probe_tool.Tool(validate) if step == role == "examples" else None

        def check_reads(tools, refs=()):
            if not attachment:
                require_tools(tools, refs)
            elif not set(refs) <= self.inputs.files.keys():
                raise ValueError("引用超出本轮已交付源码范围")

        def sealed(trace, tools, result):
            return result, dict(
                **({"delivery": attachment} if attachment else {}),
                **(
                    {"sandbox_calls": experiment.calls}
                    if experiment and experiment.calls
                    else {}
                ),
                model=trace.get("model", opencode.MODEL),
                effort=trace.get("effort", "none"),
                input_hash=digest(prompt),
                output_hash=digest(result),
                session_hash=digest([trace["scope"], trace["session"]]),
                tools=tools,
            )

        if (
            step == "draft"
            and role == "author"
            and self.inputs.checkpoint.get("prior_draft")
        ):
            recovered = recovered_draft(
                self.inputs.checkpoint["prior_draft"],
                prompt,
                validate,
                references,
                effort=self.effort,
                model=self.model_for(role),
                attachment=attachment,
                paths=self.inputs.files,
            )
            if recovered:
                self.lease.step("reuse_draft")
                return recovered
        if step in ("adjustment", "examples", "plan"):
            prior = self.inputs.checkpoint.get("prior_" + step)
            if (
                prior
                and prior.get("request") == digest(prompt)
                and prior.get("role") == role
                and prior.get("scope")
                and prior.get("session")
                and prior.get("effort", "none") == self.effort
                and prior.get("model", opencode.MODEL) == self.model_for(role)
            ):
                try:
                    check_reads(prior["tools"])
                    previous = prompts.parse(prior["result"])
                    if experiment:
                        previous, inspect = probe_tool.unwrap(previous)
                        if inspect:
                            raise ValueError("试跑未提交")
                    result = validate(previous)
                    check_reads(prior["tools"], references(result))
                    replay = sealed(prior, prior["tools"], result)
                except (ValueError, TypeError, KeyError, AttributeError, IndexError):
                    pass
                else:
                    self.lease.step("reuse_" + step)
                    return replay
        if step == role == "preliminary":
            if self.inputs.checkpoint.get("approved_brief"):
                # Approval is bound to one examiner decision. Only an automatic
                # child asking the identical question can reuse this receipt.
                prior = self.inputs.data.get("preliminary", {})
                try:
                    receipt = prior["receipt"]
                    result = validate(
                        {
                            k: v
                            for k, v in prior.items()
                            if k not in ("receipt", "decision")
                        }
                    )
                    require_tools(receipt["tools"], references(result))
                    if (
                        result["verdict"] == "通过"
                        and prior["decision"] == self.inputs.data["decision"]["id"]
                        and receipt["session_hash"]
                        and receipt.get("effort", "none") == self.effort
                        and receipt.get("model", opencode.MODEL) == self.model_for(role)
                        and receipt["input_hash"] == digest(prompt)
                        and receipt["output_hash"] == digest(result)
                    ):
                        self.lease.step("reuse_preliminary")
                        return result, receipt
                except (ValueError, TypeError, KeyError, AttributeError, IndexError):
                    pass
            prior = self.inputs.checkpoint.get("prior_preliminary")
            if (
                prior
                and prior.get("request") == digest(prompt)
                and prior.get("effort", "none") == self.effort
                and prior.get("model", opencode.MODEL) == self.model_for(role)
            ):
                try:
                    result = validate(prompts.parse(prior["result"]))
                    require_tools(prior["tools"], references(result))
                    _, receipt = sealed(prior, prior["tools"], result)
                except (ValueError, TypeError, KeyError, AttributeError, IndexError):
                    pass
                else:
                    if result["verdict"] == "通过":
                        self.lease.step("reuse_preliminary")
                        return result, receipt
        request = prompt
        tools = []
        attempts = (
            3
            if step in ("solutions", "design_tests", "draft", "blind", "reconcile")
            else 2
        )
        if attachment or (
            step == "draft" and self.inputs.checkpoint.get("repair_limit") == 2
        ):
            attempts = 2
        proposal = None
        parts = None
        read_only = False
        options = {"inline": True} if attachment else {}
        seen = set()
        note = "请检查需要实际运行的验证程序"
        # An extra turn is only for an explicit preview or measurable progress
        # on a smaller set; a stalled batch never gets another full retry.
        for index in range(3 if experiment else attempts):
            if experiment and index >= attempts and not experiment.progress:
                break
            if experiment:
                experiment.progress = False
            key = step + ("_repair" * index)
            trace = self.turn(key, role, request, **options)
            tools.extend(trace["tools"])
            try:
                row = (
                    probe_tool.parse(trace["result"])
                    if experiment
                    else prompts.parse(
                        trace["result"],
                        reconciliation=step == "reconcile",
                        drafting=step == "draft" and not parts and not read_only,
                        reviewing=audit_role(role)
                        or step in ("preliminary", "clarify", "solve", "final"),
                        question_titles=(
                            [
                                q["title"]
                                for q in (self.inputs.data.get("document") or {}).get(
                                    "questions", []
                                )
                            ]
                            if step == "draft"
                            else None
                        ),
                    )
                )
                if read_only:
                    if (
                        row != {"read_complete": True}
                        or row["read_complete"] is not True
                    ):
                        raise ValueError("已保存上轮结果，只需补读缺少的文件")
                else:
                    proposal = (
                        parts.apply(proposal, row) if parts and not experiment else row
                    )
                    parts = None
                # Parsers normalize calls and edits. Only normalized results
                # go into a receipt, never mutate the pre-repair transcript.
                if experiment:
                    result = experiment.invoke(proposal)
                    if result is None:
                        request = experiment.preview_message()
                        continue
                else:
                    result = validate(deepcopy(proposal))
                read_only = True
                check_reads(tools, references(result))
                return sealed(trace, tools, result)
            except (ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
                if isinstance(exc, TitlePart):
                    proposal = exc.proposal
                if isinstance(exc, Parts):
                    parts = exc
                note = repair_note(exc)
                if (
                    audit_role(role)
                    and isinstance(exc, json.JSONDecodeError)
                    and not parts
                    and not read_only
                ):
                    options = {"format_only": True}
                if parts:
                    if parts is not exc:
                        note = note[:280] + "。" + str(parts)
                    note = note[:1800]
                if not attachment and not read_only and (needs := missing_tools(tools)):
                    # A format error can mask an incomplete review. Ask for
                    # both in one turn, keeping tools available even for JSON
                    # repairs. Only real, completed tools count below.
                    options = {}
                    note = needs + "。先补读并重新核对，再处理以下交付问题。" + note
                if read_only:
                    instruction = (
                        '实际调用缺少的工具，完成后只返回 {"read_complete":true}。'
                    )
                elif parts:
                    instruction = parts.instruction()
                else:
                    instruction = "只重新返回完整的一个 JSON 对象。"
                if step == "reconcile" and not read_only:
                    instruction += " 每个 case 对象内部同时写 verdict、evidence、outputs、basis。先写 outputs，再简要说明 basis，禁止在外层补写 outputs。"
                request = "上轮结果未入库。" + note + "\n" + instruction
                signature = digest(
                    [trace["result"], note, sorted(set(map(tuple, tools)))]
                )
                if signature in seen:
                    break
                seen.add(signature)
        if experiment:
            raise Rejected(
                "PROBE_INCOMPLETE",
                (note if not experiment.preview else "试跑后尚未提交完整程序")[:1600],
            )
        raise Rejected("PROPOSAL_FORMAT", note[:1600])
