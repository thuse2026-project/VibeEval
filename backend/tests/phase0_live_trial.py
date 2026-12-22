"""Opt-in, isolated live trial. Use a dedicated local database and Docker engine.

Never imported by the application or discovered as a default pytest test.
This driver accepts only reviewed lab fixtures using the TinyDB reading snapshot.
"""

import hashlib
import os
import time
from unittest.mock import patch
from uuid import uuid4

import phase0_exam_probe as probe
from phase0_release import candidate, canonical, trial_binder

from app.admin.authoring_package import question_version_id, read_package
from app.db.config import get_database_url
from app.grading.four_worker import strings
from app.llm.config import load_settings
from app.stage_resources.sandbox import StageSandboxAdapter
from examples import r2_exam, r2_marking_worker


def archive(case, admin, document, image):
    stage = next(s for s in case.exam.stages if s.key == "tinydb-understanding")
    spec = case.resources.specs[stage.resource_ref].model_copy(
        update={"image_ref": image}
    )
    assert not spec.writable and spec.file_sha256 == r2_exam.source_files("01-explore")
    for path, sha in spec.file_sha256.items():
        r2_exam.checked_source("01-explore", path, sha)
    text = document.read_text(encoding="utf-8")
    phases, rule = probe.prepare(text)
    if "inspect" in phases:
        # Borrow the review phase policy only. Use the actual candidate source
        # manifest, never the legacy review exercise's modified repository.
        profile = next(s for s in case.exam.stages if s.key == "tinydb-review")
        stage = profile.model_copy(update={"task_version": spec.task_version})
    release = candidate(text.encode(), stage, spec, phases, rule)
    packed = canonical(release)
    task = (
        admin.post(probe.ROOT, json={"request_key": uuid4().hex})
        .raise_for_status()
        .json()["id"]
    )
    raw = probe.package(task, document, release=packed, kind=release["kind"])
    assert raw == probe.package(task, document, release=packed, kind=release["kind"])
    meta, sha = read_package(raw)
    assert meta.source_version == probe.COMMIT and meta.repository == "msiemens/tinydb"
    version = question_version_id(sha)
    url = f"{probe.ROOT}/{task}/items"
    pending = admin.post(url, content=raw).raise_for_status().json()
    assert pending["binding_status"] == "pending" and not pending["selectable"]
    # Same transaction and image check as the legacy upload. Only this trial
    # process has the candidate binder, and it only accepts the frozen bytes.
    with patch(
        "app.admin.authoring.bind_import", trial_binder(raw, stage, spec, phases, rule)
    ):
        ready = admin.post(url, content=raw).raise_for_status().json()
    assert ready["selectable"] and ready["question_version_id"] == version, ready[
        "message"
    ]
    assert admin.get(url + "/q1/package").raise_for_status().content == raw
    case.resources.specs.clear()
    case.flow.questions.items.clear()
    print("trial archive", version, "rule", rule.fingerprint)
    return version, spec, phases, rule


def submit(client, spec, phases, answers, *, agent=False):
    api = "/api/v2/"

    def read(path):
        return client.get(api + path).raise_for_status().json()

    def advance(path):
        response = client.post(
            api + path,
            json={
                "expected_state_version": read("attempts/current")["state_version"],
                "request_key": uuid4().hex,
            },
        )
        submitting = path.endswith("/submit")
        if not response.is_success:
            code = response.json()["detail"]["code"]
            if not (
                submitting
                and response.status_code == 409
                and code == "SUBMISSION_IN_PROGRESS"
            ):
                raise AssertionError((path.split("/")[-1], response.status_code, code))
            state = read("attempts/current")
        elif submitting:
            return response.json()
        else:
            state = response.json()
        # Poll the actual flow coordinator, never regenerate a submission or
        # advance a phase while the previous sandbox may still be alive.
        for _ in range(3):
            if state["error_code"] != "RESOURCE_CLOSE_FAILED":
                break
            print("retrying close", state["failure_count"])
            time.sleep(min(10, max(1, state["retry_at"] - state["server_now"])))
            state = read("attempts/current")
        assert not state["error_code"], state["error_code"]
        if submitting:
            assert state["status"] == "completed"
            return read(stage + "/submission")
        return state

    current = read("attempts/current")
    state = advance("attempts/" + current["attempt_id"] + "/prepare")
    stage = "stages/" + state["current_stage"]["id"]
    state = advance(stage + "/start")
    first = "phases/" + state["current_phase"]["id"]
    review = "inspect" in phases
    assert set(state["capabilities"]) == (
        {"read_repository"}
        if review
        else {"read_repository", "edit_notes", "read_notes", "use_agent"}
    )
    assert (
        read(first + "/questions")["items"]
        == phases["inspect" if review else "explore"]
    )
    assert client.get(api + first + "/answers").status_code == 403
    files = read(first + "/files")["files"]
    assert {f["path"] for f in files if f["readonly"]} == set(spec.files)
    assert len(files) == len(spec.files)
    path = next(p for p in spec.files if p.endswith("/table.py"))

    def verify_file(phase):
        source = (
            client.get(api + phase + "/file", params={"path": path})
            .raise_for_status()
            .json()
        )
        assert (
            hashlib.sha256(source["content"].encode()).hexdigest()
            == spec.file_sha256[path]
        )
        assert (
            client.put(
                api + phase + "/file",
                json={
                    "path": path,
                    "expected_version": source["version"],
                    "content": "changed",
                },
            ).status_code
            == 403
        )
        assert client.get(
            api + phase + "/file", params={"path": "QUESTION.md"}
        ).status_code in (403, 422)
        assert client.post(api + phase + "/test-run", json={}).status_code == 403

    verify_file(first)
    note = {"expected_revision": 0, "text": "只读源码定位记录"}
    conversations = first + "/agent/conversations"
    if review:
        assert client.get(api + first + "/notes").status_code == 403
        assert client.get(api + conversations).status_code == 403
    else:
        client.put(api + first + "/notes", json=note).raise_for_status()
        assert read(conversations)["items"] == []
    if agent and not review:
        client.post(api + conversations, json={}).raise_for_status()
        cid = read(conversations)["items"][0]["conversation_id"]
        dialog = api + conversations + "/" + cid
        turn = (
            client.post(
                dialog + "/turns",
                json={
                    "request_key": uuid4().hex,
                    "text": "请用只读工具查阅 "
                    + path
                    + " 并指出 Table 类所在文件。只回答文件路径。",
                    "mode": "read_only",
                },
            )
            .raise_for_status()
            .json()
        )
        run = dialog + "/runs/" + turn["run_id"]
        result = client.post(run + "/advance").raise_for_status().json()
        assert result["status"] == "completed", result["status"]
        print("candidate Agent completed")
    state = advance(first + "/finish")
    second = "phases/" + state["current_phase"]["id"]
    permissions = {"read_repository", "edit_answers"}
    if not review:
        permissions.add("read_notes")
    assert set(state["capabilities"]) == permissions
    assert client.get(api + conversations).status_code in (403, 404, 409)
    assert client.get(api + second + "/agent/conversations").status_code == 403
    assert client.put(api + second + "/notes", json=note).status_code == 403
    if not review:
        assert read(second + "/notes")["value"] == note["text"]
    else:
        assert client.get(api + second + "/notes").status_code == 403
        invalid = {"conclusion": "found", "reports": [{"location": "only"}]}
        assert (
            client.put(
                api + second + "/answers/findings",
                json={"expected_revision": 0, "value": invalid},
            ).status_code
            == 422
        )
    verify_file(second)
    questions = phases["review" if review else "answer"]
    assert read(second + "/questions")["items"] == questions
    assert set(answers) == {q["id"] for q in questions}
    for key, value in answers.items():
        if value:
            client.put(
                api + second + "/answers/" + key,
                json={"expected_revision": 0, "value": value},
            ).raise_for_status()
    receipt = advance(stage + "/submit")
    assert read(stage + "/submission")["content_sha256"] == receipt["content_sha256"]
    print("sealed", receipt["content_sha256"])
    return receipt


def mark(case, admin, session, receipt, version, phases, rule, answers, limits):
    root = "/api/v1/admin/r2/submissions/" + receipt["id"] + "/four-stage/"

    def materials():
        return admin.post(root + "materials").raise_for_status().json()

    # No examiner "materials" request before the first sweep: the real worker
    # must discover this dynamic receipt and create its own grading job.
    for _ in range(2):
        assert r2_marking_worker.sweep(case.app, session_id=session) == 1
        sealed = materials()
        assert sealed["metadata"]["question_version_id"] == version
        assert sealed["metadata"]["marking_rule_hash"] == rule.fingerprint
        assert (
            sealed["questions"] == phases["review" if "review" in phases else "answer"]
            and sealed["answers"] == answers
        )
        assert {c["key"]: c["label"] for c in sealed["rubric"]} == {
            c.key: c.label for c in rule.criteria
        }
        component = sealed["components"]["answers"]
        print("worker", component["status"], component.get("attempts", []))
        if component["status"] != "retryable":
            break
    assert component["status"] == "suggested"
    assert not component["suggestion"]["review_note"]
    scores = {}
    for mark in component["suggestion"]["marks"]:
        key = mark["key"]
        criterion = next(c for c in rule.criteria if c.key == key)
        answer = answers[criterion.answer_id]
        parts = list(strings(answer["reports"] if isinstance(answer, dict) else answer))
        has_answer = any(part.strip() for part in parts)
        assert bool(mark["quote"]) == has_answer
        if has_answer:
            assert any(mark["quote"] in part for part in parts)
        assert mark["reason"].strip() and 0 <= mark["score"] <= criterion.maximum
        if not has_answer:
            assert mark["score"] == 0
        scores[key] = mark["score"]
    total = sum(scores.values())
    print("suggestion", total, sorted(scores.items()))
    assert limits[0] <= total <= limits[1]
    assert r2_marking_worker.sweep(case.app, session_id=session) == 0
    body = {
        "revision": sealed["revision"],
        "scores": scores,
        "reason": "隔离试考按区间及引用校验后采用模型建议",
    }
    assert (
        admin.post(root + "review", json=body).raise_for_status().json()["final"]
        == total
    )
    admin.post(
        root + "publish",
        json={"confirm": True, "revision": materials()["exam"]["revision"]},
    ).raise_for_status()
    assert materials()["exam"]["publication"]["total"] == total
    assert admin.post(root + "review", json=body).status_code == 409
    assert r2_marking_worker.sweep(case.app, session_id=session) == 0
    print("published and locked", total)
    return total


def run(engine, image, source, samples, *, agent=False):
    url = get_database_url()
    if not __debug__ or (
        os.getenv("VIBEEVAL_TEST_EXAMINER_ROOMS") != "1"
        or url.host != "127.0.0.1"
        or url.query
        or not samples
        or os.getenv("VIBEEVAL_PHASE0_LIVE") != "1"
        or not load_settings().api_key
    ):
        raise RuntimeError(
            "Opt in with an isolated local test DB, Docker and model proxy"
        )
    case = probe.integration.BindingTests()
    try:
        case.setUp()
        sandbox = StageSandboxAdapter(engine, "phase0-runsc")
        sandbox.settings = (None, sandbox.backend_ref)
        assert sandbox.check_paper_image(image)
        case.resources.sandbox = sandbox
        case.resources.settings = load_settings()
        case.resources.client = None
        owner = "trial_" + uuid4().hex[:12]
        accounts = case.app.state.auth.accounts
        accounts[owner] = dict(accounts["author"])
        admin = case.admin_client(owner)
        version, spec, phases, rule = archive(case, admin, source, image)
        totals = []
        for index, (answers, limits) in enumerate(samples):
            client, session = case.admit(admin, version)
            receipt = submit(client, spec, phases, answers, agent=agent and index == 0)
            totals.append(
                mark(
                    case,
                    admin,
                    session,
                    receipt,
                    version,
                    phases,
                    rule,
                    answers,
                    limits,
                )
            )
        return totals
    finally:
        case.doCleanups()
