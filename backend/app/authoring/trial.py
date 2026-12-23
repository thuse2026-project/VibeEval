"""Real HTTP, sandbox and grading paths in a separately migrated trial database.

ASGI is in-process, with no public listener. A disposable principal can select
only the exact archived candidate. No fixture adapters or preassigned scores.
"""

import os
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.admin.accounts import hash_password
from app.admin.paper_binding import resolve_bound_versions
from app.authoring import certificate, sources
from app.authoring.certificate import (
    PAIR_SAMPLES,
    TEXT_SAMPLES,
    TrialPermit,
    binding_hash,
    contrast_outcome,
    distinguished,
    risk_hash,
)
from app.authoring.jobs import Rejected
from app.authoring.opencode import RunError
from app.db.models import ExamGradePublication, PaperVersionBinding, StageGradingJob
from app.db.session import create_db_engine
from app.exam_flow.types import digest
from app.grading.curated import PROFILE as CURATED
from app.grading.four_worker import strings
from app.grading.python_scenarios import PROFILE, PUBLIC_PATH
from app.llm.config import load_settings
from app.submissions.storage import SnapshotStore
from examples import r2_marking_worker
from examples.exam_flow import build_stage_app
from examples.r2_exam import Questions

HEADERS = {"X-VibeEval-Request": "1"}
API = "/api/v2/"
ADMIN = "/api/v1/admin/r2/"


def ensure(condition, step):
    if not condition:
        raise Rejected("TRIAL_FAILED", "隔离试考未通过，请核对" + step)


def ok(reply, step):
    ensure(reply.is_success, step + "（HTTP " + str(reply.status_code) + "）")
    return reply.json() if reply.content else None


@contextmanager
def trial_factory(live):
    with live() as db:
        primary = db.scalar(text("select current_database()"))
        url = db.get_bind().url
    dedicated = os.getenv("VIBEEVAL_AUTHORING_TRIAL_DATABASE_URL")
    name = os.getenv("VIBEEVAL_AUTHORING_TRIAL_DB")
    if dedicated:
        url = make_url(dedicated)
        if url.drivername not in ("postgresql", "postgresql+psycopg"):
            raise RunError("TRIAL_DB")
        url = url.set(drivername="postgresql+psycopg")
    elif name:
        url = url.set(database=name)
    else:
        raise RunError("TRIAL_DB")
    if not url.database or url.database == primary:
        raise RunError("TRIAL_DB")
    engine = create_db_engine(url)
    try:
        with engine.connect() as conn:
            actual = conn.scalar(text("select current_database()"))
            if actual != url.database or actual == primary:
                raise RunError("TRIAL_DB")
        yield sessionmaker(engine, expire_on_commit=False)
    finally:
        engine.dispose()


class TrialCatalogue:
    def __init__(self, username, version):
        self.username = username
        self.version = version

    def resolve_versions(self, db, examiner, versions):
        if examiner != self.username or versions != [self.version]:
            return {}
        return resolve_bound_versions(db, versions)


def admit(admin, client, version):
    room = ok(
        admin.post(
            ADMIN + "rooms",
            json=dict(
                candidate_name="内部试考",
                admission_expires_at=int(time.time()) + 3600,
                request_key=uuid4().hex,
                paper=dict(
                    same_repository_only=True, items=[dict(question_version_id=version)]
                ),
            ),
        ),
        "按版本组卷",
    )
    client.get("/api/v1/sessions/current")
    sid = ok(
        client.post("/api/v1/sessions/verify-token", json={"token": room["token"]}),
        "试考准入",
    )["session_id"]
    ok(client.post(f"/api/v1/sessions/{sid}/exam-access"), "考试授权")
    return sid


def sample_answers(doc, questions, sample, contrast=None):
    if sample in ("equivalent", "mistake"):
        ensure(not doc.coding and contrast and contrast.get(sample), "评分对照材料")
        answers = sample_answers(doc, questions, "reference")
        key = contrast["answer_id"]
        ensure(key in answers, "对照题号")
        if key == "findings":
            answers[key]["reports"] = contrast[sample]
        else:
            answers[key] = contrast[sample]
        return answers
    if doc.kind == "code_review":
        findings = [q.model_dump() for q in doc.questions[0].findings]
        ensure(findings, "审阅报告样例")
        value = {"conclusion": "found", "reports": findings}
        if sample == "partial":
            value["reports"] = [
                dict(
                    findings[0],
                    cause="尚未定位",
                    trigger="待查",
                    actual="待查",
                    expected="待查",
                )
            ]
        return {"findings": value if sample != "blank" else ""}
    return {
        q["id"]: (
            (part.sample or part.reference)
            if sample == "reference" or (sample == "partial" and i == 0)
            else ""
        )
        for i, (q, part) in enumerate(zip(questions, doc.questions, strict=True))
    }


class CandidatePath:
    def __init__(self, lease, client, compiled, files, changes, sample, contrast=None):
        self.lease = lease
        self.client = client
        self.compiled = compiled
        self.files = files
        self.changes = changes
        self.sample = sample
        self.contrast = contrast
        self.probes = []

    def get(self, endpoint, **params):
        self.lease.check()
        return ok(
            self.client.get(API + endpoint, params=params),
            "读取 " + endpoint.rsplit("/", 1)[-1],
        )

    def advance(self, path):
        state = self.get("attempts/current")
        reply = self.client.post(
            API + path,
            json={
                "expected_state_version": state["state_version"],
                "request_key": uuid4().hex,
            },
        )
        submitting = path.endswith("/submit")
        if (
            submitting
            and reply.status_code == 409
            and reply.json()["detail"]["code"] == "SUBMISSION_IN_PROGRESS"
        ):
            state = self.get("attempts/current")
        else:
            state = ok(reply, "阶段转换 " + path.rsplit("/", 1)[-1])
            if submitting:
                return state
        for _ in range(3):
            if state.get("error_code") != "RESOURCE_CLOSE_FAILED":
                break
            time.sleep(min(10, max(1, state["retry_at"] - state["server_now"])))
            state = self.get("attempts/current")
        ensure(
            not state.get("error_code"), "工作区 " + str(state.get("error_code", ""))
        )
        if submitting:
            ensure(state["status"] == "completed", "交卷")
            return self.get(self.stage + "/submission")
        return state

    def permissions(self, state, phase):
        ensure(set(state["capabilities"]) == set(phase.capabilities), "阶段权限")
        prefix = "phases/" + state["current_phase"]["id"]
        ensure(
            self.get(prefix + "/questions")["items"] == self.compiled.phases[phase.key],
            "公开题面",
        )
        ensure(
            self.client.get(
                API + prefix + "/file", params={"path": "QUESTION.md"}
            ).status_code
            in (403, 422)
            or "QUESTION.md" in self.files,
            "私有文件隔离",
        )
        return prefix

    def write(self, phase, path, value):
        return self.client.put(
            API + phase + "/file",
            json={
                "path": path,
                "content": value,
                "expected_version": self.initial[path]["version"],
            },
        )

    def public_test(self, phase, expected):
        result = ok(
            self.client.post(API + phase + "/test-run", json={}), "运行公开测试"
        )
        count = 1
        if self.compiled.objective.get("profile") == CURATED:
            count = sum(
                len(group["probes"])
                for group in self.compiled.objective["criteria"]
                if group["public"]
            )
        ensure(
            result["exit_code"] == expected
            and result["evidence_recorded"]
            and count > 0
            and re.search(rf"^Ran {count} tests? in ", result["output"], re.M),
            "公开测试的基线或参考实现",
        )
        self.probes.append(result["exit_code"])

    def exercise(self):
        state = self.get("attempts/current")
        state = self.advance("attempts/" + state["attempt_id"] + "/prepare")
        self.stage = "stages/" + state["current_stage"]["id"]
        state = self.advance(self.stage + "/start")
        a, b = self.compiled.stage.phases
        first = self.permissions(state, a)
        code = self.compiled.draft.coding
        notes = "edit_notes" in a.capabilities
        ensure(
            self.client.get(API + first + "/answers").status_code == 403, "提前答题限制"
        )
        files = self.get(first + "/files")["files"]
        ensure(
            len(files) == len(self.files)
            and {x["path"] for x in files} == set(self.files)
            and {f["path"] for f in files if not f["readonly"]}
            == set(self.compiled.spec.writable),
            "可见和可写文件清单",
        )
        # Read every admitted file via the same routes and compare byte-for-byte.
        self.initial = {
            p: self.get(first + "/file", path=p) for p in self.compiled.spec.files
        }
        ensure(
            {p: d["content"] for p, d in self.initial.items()} == self.files,
            "考生源码摘要",
        )
        readonly = PUBLIC_PATH if code else self.compiled.spec.files[0]
        curated = code and self.compiled.objective.get("profile") == CURATED
        if curated and self.compiled.stage.key == "booking-window":
            readonly = "tests/test_window.py"
        ensure(self.write(first, readonly, "changed").status_code == 403, "只读范围")
        note = {"expected_revision": 0, "text": "核对源码入口与调用顺序"}
        if notes:
            ok(self.client.put(API + first + "/notes", json=note), "探索笔记")
        else:
            ensure(
                self.client.get(API + first + "/notes").status_code == 403, "笔记隔离"
            )
        if "use_agent" in a.capabilities:
            ensure(
                self.get(first + "/agent/conversations")["items"] == [], "考生独立会话"
            )
        else:
            ensure(
                self.client.get(API + first + "/agent/conversations").status_code
                == 403,
                "禁用 Agent",
            )
        if code:
            ensure(
                state["current_phase"]["public_test_profile"]
                == (CURATED if curated else PROFILE),
                "公开测试配置",
            )
            ensure(
                self.client.post(
                    API + first + "/test-run", json={"command": "unapproved"}
                ).status_code
                == 422,
                "测试命令白名单",
            )
            self.public_test(first, 1)
            for path, value in self.changes.items():
                ok(self.write(first, path, value), "保存参考实现")
                if self.files[path] != value:
                    ensure(
                        self.write(first, path, value).status_code == 409,
                        "并发保存保护",
                    )
            self.public_test(first, 0)
        else:
            ensure(
                self.client.post(API + first + "/test-run", json={}).status_code == 403,
                "禁用终端",
            )
        state = self.advance(first + "/finish")
        second = self.permissions(state, b)
        ensure(
            state["current_phase"].get("public_test_profile") is None, "冻结后测试配置"
        )
        ensure(
            self.client.get(API + first + "/agent/conversations").status_code
            in (403, 404, 409)
            and self.client.get(API + second + "/agent/conversations").status_code
            == 403,
            "收回 Agent",
        )
        ensure(
            self.client.post(API + second + "/test-run", json={}).status_code == 403,
            "收回终端",
        )
        ensure(
            self.client.put(API + second + "/notes", json=note).status_code == 403,
            "收回笔记编辑",
        )
        if notes:
            ensure(self.get(second + "/notes")["value"] == note["text"], "探索笔记保留")
        else:
            ensure(
                self.client.get(API + second + "/notes").status_code == 403,
                "独立作答权限",
            )
        for path in self.compiled.spec.writable or (readonly,):
            ensure(
                self.get(second + "/file", path=path)["content"]
                == self.changes.get(path, self.files[path]),
                "冻结内容",
            )
            ensure(
                self.write(second, path, "late").status_code == 403, "冻结后禁止编辑"
            )
            ensure(
                self.write(first, path, "late").status_code in (403, 404, 409),
                "阶段结束后禁止编辑",
            )
        answers = sample_answers(
            self.compiled.draft, self.compiled.phases[b.key], self.sample, self.contrast
        )
        if "findings" in answers:
            bad = {"conclusion": "found", "reports": [{"location": "only"}]}
            ensure(
                self.client.put(
                    API + second + "/answers/findings",
                    json={"value": bad, "expected_revision": 0},
                ).status_code
                == 422,
                "结构化报告字段",
            )
        for key, value in answers.items():
            if value:
                ok(
                    self.client.put(
                        API + second + "/answers/" + key,
                        json={"value": value, "expected_revision": 0},
                    ),
                    "提交参考作答",
                )
        receipt = self.advance(self.stage + "/submit")
        ensure(
            self.get(self.stage + "/submission")["content_sha256"]
            == receipt["content_sha256"],
            "回执与重读",
        )
        return receipt, answers


def text_scores(compiled, answers, materials, suggestion, sample):
    rules = {c.key: c for c in compiled.rule.criteria}
    ensure(
        {c["key"]: c["label"] for c in materials["rubric"]}
        == {k: v.label for k, v in rules.items()},
        "本题分项",
    )
    scores = {}
    for mark in suggestion["marks"]:
        criterion = rules[mark["key"]]
        answer = answers[criterion.answer_id]
        parts = list(strings(answer["reports"] if isinstance(answer, dict) else answer))
        score = mark["score"]
        ensure(
            mark["reason"].strip()
            and score is not None
            and 0 <= score <= criterion.maximum,
            "评分范围与依据",
        )
        if any(v.strip() for v in parts):
            ensure(
                mark["quote"] and any(mark["quote"] in v for v in parts),
                "引用的答卷原文",
            )
        else:
            ensure(score == 0 and not mark["quote"], "空答案处理")
        scores[mark["key"]] = score
    total = sum(scores.values())
    ensure(set(scores) == set(rules), "评分项覆盖")
    if sample in ("reference", "equivalent"):
        ensure(80 <= total <= 100, "参考答案得分区间")
    elif sample == "partial":
        ensure(0 < total < 100, "部分答案得分区间")
    elif sample == "blank":
        ensure(total == 0, "空卷得分")
    else:
        ensure(sample == "mistake", "试考类型")
    return scores


def code_scores(compiled, answers, materials, suggestion, changes):
    rule = compiled.objective
    objective = materials["components"]["objective"]
    ensure(
        materials["metadata"]["objective_sha256"] == rule["fingerprint"]
        and objective.get("rule_sha256") == rule["fingerprint"]
        and objective["status"] == "completed"
        and objective["score"] == 70
        and not objective.get("cap"),
        "参考实现的客观判分",
    )
    ensure(
        {f["path"]: f["content"] for f in materials["files"]}
        == {**rule["baseline"], **changes},
        "封存代码",
    )
    for question in suggestion["questions"]:
        for mark in question["marks"]:
            ensure(
                mark["answer_quote"]
                and mark["answer_quote"] in answers[question["question_id"]],
                "冻结问答原文",
            )
            if mark["criterion_id"] in ("check", "coverage"):
                ensure(mark["evidence"], "冻结问答证据")
    scores = materials["fixed_answers"]
    ensure(scores and 14 <= sum(scores.values()) <= 20, "冻结问答参考答案区间")
    return scores


def reviewable_note(result, contrast):
    suggestion = result.get("suggestion") or {}
    note = suggestion.get("review_note")
    if (
        contrast
        and contrast.get("profile") in ("standard", "expanded")
        and result.get("status") == "needs_review"
        and isinstance(note, str)
        and note.strip()
        and sources.safe_material(note)
        and suggestion.get("marks")
        and all(type(m.get("score")) in (int, float) for m in suggestion["marks"])
    ):
        return note
    return None


def grade(
    lease,
    app,
    admin,
    sid,
    receipt,
    version,
    compiled,
    answers,
    changes,
    sample,
    contrast=None,
):
    root = ADMIN + "submissions/" + receipt["id"] + "/four-stage/"

    def materials():
        return ok(admin.post(root + "materials"), "评分材料")

    def sweep():
        lease.check()
        return r2_marking_worker.sweep(app, session_id=sid)

    for _ in range(2):
        ensure(sweep() == 1, "评分 Worker 发现该回执")
        sealed = materials()
        meta = sealed["metadata"]
        ensure(
            meta["question_version_id"] == version
            and meta["marking_rule_hash"] == compiled.rule.fingerprint,
            "评分版本",
        )
        ensure(
            sealed["answers"] == answers
            and sealed["questions"] == compiled.phases[compiled.stage.phases[1].key]
            and sealed["task_prompts"][0]["body"] == compiled.draft.first,
            "封存题面与答卷",
        )
        result = sealed["components"]["answers"]
        if result["status"] != "retryable":
            break
    note = reviewable_note(result, contrast) if not compiled.draft.coding else None
    attempts = result.get("attempts") or []
    if attempts and attempts[-1].get("failure") in (
        "ANSWER_QUOTE_MISMATCH",
        "UNKNOWN_ANSWER_PASSAGE",
    ):
        raise Rejected(
            "TRIAL_FAILED",
            "评分服务给出的依据无法在对应作答中定位。已保留草稿和已完成的样例，本次无效评分不会用于入库。",
        )
    ensure(
        note
        or (
            result["status"] == "suggested"
            and not result["suggestion"].get("review_note")
        ),
        "真实评分建议与证据，样例需要人工复核",
    )
    ensure(sweep() == 0, "重复评分保护")
    objective = process = None
    if compiled.draft.coding:
        scores = code_scores(compiled, answers, sealed, result["suggestion"], changes)
        objective = sealed["components"]["objective"]["score"]
        proposal = ok(admin.post(root + "suggest-process"), "过程建议")
        sealed = materials()
        value = proposal.get("suggestion") or {}
        ensure(
            proposal == sealed["components"]["process"]
            and value.get("score") is not None
            and value.get("evidence"),
            "过程建议证据",
        )
        process = value["score"]
        editable = {"process.total": process}
    else:
        scores = text_scores(compiled, answers, sealed, result["suggestion"], sample)
        editable = scores
    body = dict(
        revision=sealed["revision"],
        scores=editable,
        reason=(
            "仅封存隔离试考分数供考官核对，评分疑点未解决，入库前必须人工确认"
            if note
            else "隔离试考核对分项、样例区间及原文依据后采纳建议"
        ),
    )
    if compiled.draft.coding:
        invalid = {**body, "scores": {**editable, next(iter(scores)): 0}}
        ensure(
            admin.post(root + "review", json=invalid).status_code == 422, "考官评定权限"
        )
    decision = ok(admin.post(root + "review", json=body), "考官复核")
    total = decision["final"]
    ensure(
        total == round((objective or 0) + (process or 0) + sum(scores.values()), 2),
        "复核总分",
    )
    ok(
        admin.post(
            root + "publish",
            json={"confirm": True, "revision": materials()["exam"]["revision"]},
        ),
        "试考成绩锁定",
    )
    ensure(
        materials()["exam"]["publication"]["total"] == total
        and admin.post(root + "review", json=body).status_code == 409
        and sweep() == 0,
        "发布后的锁定及回查",
    )
    return dict(
        sample=sample,
        receipt=receipt["content_sha256"],
        submission_id=receipt["id"],
        answers_hash=digest(answers),
        rule=compiled.rule.fingerprint,
        worker_completed=True,
        suggestion_hash=digest(result["suggestion"]),
        **({"review_note": note} if note else {}),
        attempts=result.get("attempts", []),
        answers=sum(scores.values()),
        scores=scores,
        objective=objective,
        process=process,
        total=total,
        locked=True,
    )


def retire(resources, sid, version):
    """A failed or cancelled trial must not leave a running workspace."""
    with resources._locked(sid) as (_, state, row):
        if (
            state.stage.definition.question_version_id != version
            or not row
            or not row.sandbox_id
        ):
            return
        resources.sandbox.close_workspace(
            resources._view(row, state, status="submitting")
        )
        row.sandbox_id, row.status = None, "frozen"


def accept_dispute(lease, compiled, version, contrast, decision, trials, trial_at):
    """Recheck the locked isolated submissions. No candidate or model runs here."""
    ensure(contrast and not compiled.draft.coding, "文字题评分对照")
    check = certificate.target(contrast)
    ensure(
        contrast_outcome(trials, check) == "disputed"
        and decision["hash"]
        == risk_hash(decision["source"], decision["proof"], trials, check),
        "考官确认的试考版本",
    )
    seal = verify_locked(lease, compiled, version, contrast, trials)
    return dict(
        seal=seal,
        proof=decision["proof"],
        receipt=dict(
            protocol=certificate.protocol(contrast),
            contrast=check,
            version=version,
            worker=compiled.release["worker"],
            release_hash=digest(compiled.release),
            trials=trials,
            at=trial_at,
            risk_decision=decision,
        ),
    )


def verify_locked(lease, compiled, version, contrast, trials, expected_seal=None):
    questions = compiled.phases[compiled.stage.phases[1].key]
    with trial_factory(lease.factory) as factory, factory() as db:
        archive = db.get(PaperVersionBinding, version)
        ensure(archive is not None, "隔离试考归档")
        seal = binding_hash(archive)
        if expected_seal:
            ensure(
                expected_seal == seal
                and distinguished(trials, certificate.target(contrast)),
                "已完成的试考对照",
            )
        for row in trials:
            sid = row["submission_id"]
            grade_job = db.get(StageGradingJob, sid)
            publication = db.scalar(
                select(ExamGradePublication).where(
                    ExamGradePublication.record["stages"][0]["submission_id"].astext
                    == sid
                )
            )
            ensure(grade_job and publication, "试考评分与发布记录")
            answers = sample_answers(compiled.draft, questions, row["sample"], contrast)
            graded = grade_job.components["answers"]
            review = grade_job.components["examiner_review"]
            suggestion = graded["suggestion"]
            ensure(
                grade_job.basis["question_version_id"] == version
                and grade_job.basis["content_sha256"] == row["receipt"]
                and digest(answers) == row["answers_hash"]
                and (
                    (
                        graded["status"] == "suggested"
                        and not row.get("review_note")
                        and not suggestion.get("review_note")
                    )
                    or (
                        row.get("review_note")
                        and reviewable_note(graded, contrast) == row["review_note"]
                    )
                )
                and digest(suggestion) == row["suggestion_hash"]
                and grade_job.components["marking_rule_hash"]
                == row["rule"]
                == compiled.rule.fingerprint
                and {m["key"]: m["score"] for m in suggestion["marks"]}
                == row["scores"]
                == review["scores"]
                and len(publication.record["stages"]) == 1
                and publication.record["total"] == review["final"] == row["total"],
                "锁定的试考答卷和逐项得分",
            )
    return seal


def discriminate(lease, trials, contrast):
    """Only compare completed, locked trial submissions on the chosen point."""
    pair = certificate.protocol(contrast) == certificate.PAIR
    criterion = contrast["criterion"]
    check = certificate.target(contrast)
    ensure(contrast_outcome(trials, check) is not None, "试考答卷完整性和得分区间")
    if distinguished(trials, check):
        return check
    probe = contrast["probe"]
    scores = {t["sample"]: t["scores"][criterion] for t in trials}
    lease.save(contrast_failure=dict(**check, probe=probe, scores=scores))
    comparison = "" if pair else f"等义表达得 {scores['equivalent']} 分，"
    explanation = (
        "该评分点已区分两种回答。评分服务仍标记了需要人工复核的内容，请核对试考记录。"
        if certificate.target_scores_differ(scores, check["maximum"])
        else "正确答案应在该点评满分，关键误解应扣分。"
    )
    raise Rejected(
        "TRIAL_CONTRAST",
        f"第 {probe['question'][1:]} 问第 {probe['mark'][1:]} 个评分点满分 {check['maximum']} 分。"
        f"试考中参考答案得 {scores['reference']} 分，{comparison}"
        f"关键误解得 {scores['mistake']} 分。{explanation}",
    )


def run(
    lease,
    compiled,
    manifest,
    fingerprint,
    files,
    changes,
    contrast=None,
    *,
    retained=(),
):
    username = "trial_" + uuid4().hex[:20]
    secret = secrets.token_urlsafe(32)
    root = Path(
        os.environ.get(
            "VIBEEVAL_AUTHORING_TRIAL_SNAPSHOTS",
            Path(__file__).resolve().parents[3] / "runtime" / "authoring-trials",
        )
    )
    with trial_factory(lease.factory) as factory:
        app = build_stage_app(
            Questions(None),
            {},
            factory=factory,
            accounts={
                username: dict(name="内部试考", password_hash=hash_password(secret))
            },
            settings=load_settings(),
            snapshots=SnapshotStore(root),
        )
        with factory.begin() as db:
            stage = compiled.bind_checked(db, app, manifest, fingerprint)
            version = stage.question_version_id
            seal = binding_hash(db.get(PaperVersionBinding, version))
        app.state.question_bank = TrialCatalogue(username, version)
        app.state.stage_resources.authoring_trial = TrialPermit(version, seal)
        app.state.stage_resources.trial_meter = lease
        app.state.stage_resources.authoring_trial_worker = compiled.release["worker"][
            "prompt"
        ]
        # Only one application lifespan. Each candidate gets a clean cookie jar.
        trials = list(retained)
        with TestClient(app, headers=HEADERS) as admin:
            ok(
                admin.post(
                    "/api/v1/admin/login",
                    json={"username": username, "password": secret},
                ),
                "试考身份",
            )
            ensure(bool(contrast) != compiled.draft.coding, "当前版本的试考清单")
            samples = ["reference"] if compiled.draft.coding else list(TEXT_SAMPLES)
            if certificate.protocol(contrast) == certificate.PAIR:
                samples = list(PAIR_SAMPLES)
                from app.grading.four_worker import blank_suggestion

                questions = compiled.phases[compiled.stage.phases[1].key]
                empty = sample_answers(compiled.draft, questions, "blank")
                rules = [
                    dict(key=c.key, answer_id=c.answer_id, maximum=c.maximum)
                    for c in compiled.rule.criteria
                ]
                ensure(blank_suggestion(rules, empty) is not None, "空卷零分规则")
            if retained:
                ensure(
                    contrast
                    and [r["sample"] for r in retained] == samples[: len(retained)]
                    and len(retained) < len(samples)
                    and all(
                        r.get("locked") and r.get("worker_completed") for r in retained
                    ),
                    "已完成试考的顺序",
                )
                ensure(
                    verify_locked(lease, compiled, version, contrast, retained) == seal,
                    "已完成试考的版本",
                )
                lease.save(trials=trials)
                samples = samples[len(retained) :]

            def exercise(sample):
                lease.check()
                lease.step("trial", sample=sample)
                examiner = TestClient(app, headers=HEADERS)
                examiner.cookies.update(admin.cookies)
                client = TestClient(app, headers=HEADERS)
                sid = None
                try:
                    sid = admit(examiner, client, version)
                    exam = CandidatePath(
                        lease, client, compiled, files, changes, sample, contrast
                    )
                    receipt, answers = exam.exercise()
                    lease.step("grading", sample=sample)
                    report = grade(
                        lease,
                        app,
                        examiner,
                        sid,
                        receipt,
                        version,
                        compiled,
                        answers,
                        changes,
                        sample,
                        contrast,
                    )
                    report.update(public_tests=exam.probes)
                    return report
                finally:
                    examiner.close()
                    client.close()
                    if sid:
                        retire(app.state.stage_resources, sid, version)

            # Keep the manifest order even when disposable candidates finish
            # out of order. Every submission still takes the full HTTP path.
            count = os.getenv("VIBEEVAL_AUTHORING_TRIAL_WORKERS", "1")
            workers = min(
                len(samples), int(count) if count in {"2", "3", "4", "5"} else 1
            )
            if workers == 1:
                for sample in samples:
                    trials.append(exercise(sample))
                    lease.save(trials=trials)
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    for report in pool.map(exercise, samples):
                        trials.append(report)
                        lease.save(trials=trials)
        discrimination = discriminate(lease, trials, contrast) if contrast else None
        return seal, dict(
            protocol=certificate.protocol(contrast),
            contrast=discrimination,
            version=version,
            worker=compiled.release["worker"],
            release_hash=digest(compiled.release),
            trials=trials,
            at=int(time.time()),
        )
