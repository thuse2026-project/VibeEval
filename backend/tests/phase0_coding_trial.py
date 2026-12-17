"""End-to-end hand-authored controls. Requires a disposable PG + local runsc.

The restricted binder is installed only in this test process. It checks the
whole recomputed package and cannot bind new uploads from a user.
"""

import argparse
import os
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import docker
import phase0_code_examples as examples
import phase0_exam_probe as probe

from app.admin.authoring_package import question_version_id, read_package
from app.authoring import verification
from app.authoring.compiler import compile_draft, pack
from app.authoring.draft import Draft, FieldValue, Mark, Question, SourceLine
from app.authoring.images import files_hash
from app.db.config import get_database_url
from app.exam_flow.types import digest
from app.grading.python_scenarios import PROFILE, PUBLIC_PATH
from app.llm.config import load_settings
from app.stage_resources.sandbox import StageSandboxAdapter
from examples import r2_marking_worker


def trial_draft(kind, plan, path, version):
    bug = kind == "bug_fix"

    def field(text, source="考官", *refs):
        return FieldValue(value=text, source=source, refs=list(refs))

    fields = {
        "C1": field("msiemens/tinydb @ " + version, "源码", "batch"),
        "C2": field(
            "只考查编号分配与失败恢复，排除并发及底层文件损坏"
            if bug
            else "在 MemoryStorage 中只读预览批次编号，不要求支持并发"
        ),
        "C3": field(
            "从 "
            + path
            + " 的 Table.insert_multiple 与 insert 开始，只有该文件可修改。",
            "源码",
            "batch",
            "next",
        ),
        "C4": field(
            ("40" if bug else "50")
            + " 分钟编程，10 分钟独立问答。冻结后仅查阅代码和作答。",
            "默认",
        ),
        "C5": field(
            "客观行为 70，独立问答 20，过程 10。各用例和分值见私有评测。", "默认"
        ),
    }
    if bug:
        title = "插入失败后的编号恢复"
        fields.update(
            {
                "B1": field(
                    "未写入的记录不得消耗编号，原异常继续向外传播。", "源码", "update"
                ),
                "B2": field("空表与已有记录，单条与批量，成功路径保留显式编号规则。"),
                "B3": field(
                    "写入前推进了编号缓存，异常后未恢复。" + plan.cap_basis,
                    "源码",
                    "update",
                    "next",
                ),
                "B4": field(
                    "冻结后核对因果关系和回归边界，用本人的代码和验证记录支持判断。"
                ),
            }
        )
        first = (
            "在空表调用 insert_multiple([{}, None]) 失败后，下一次 insert({}) 应返回 1，"
            "目前会跳号。修复单条和批量写入在输入校验或 JSON 序列化失败后的行为。"
            "未落库的记录不应占用编号，保留原有异常和已成功写入的记录，正常显式和自动编号规则不变。"
            "不考虑并发或文件损坏。"
        )
        q1 = "解释失败后为什么出现跳号、修复位置和你核对根因的依据。"
        a1 = "Table.insert 和 insert_multiple 在写入前推进了 _next_id，失败后缓存与实际记录错位。我的 _update_table 在异常时清空 _next_id 并重新抛出异常，下次依据真实记录分配编号。我对照了写入前后的路径和公开测试。"
        anchors = [
            "说清未落库时推进缓存与后续跳号的联系",
            "在公共更新路径或等价位置处理异常并保留原因",
        ]
        verification = "公开测试中空表批量写入包含 None，抛出 ValueError 后表仍为空，接着插入返回 1。修改前失败，修改后通过。只针对 ValueError 可能漏掉序列化失败，补测 JSONStorage 的单条写入不可序列化对象，应抛 TypeError，下一条编号仍为 1。"
    else:
        title = "不落库的批次编号预览"
        fields.update(
            {
                "F1": field(
                    "用户需要在导入前预览编号。现有 insert_multiple 会直接写入。",
                    "源码",
                    "batch",
                ),
                "F2": field("不写数据、不消耗编号、保持显式编号及原异常。"),
                "F3": field(
                    "代码对照以各场景的真实返回值、异常、记录数与随后编号为准。",
                    "源码",
                    "next",
                ),
                "F4": field("冻结时说明隔离方案和额外验证需要。"),
            }
        )
        first = (
            "请在 Table 上新增 preview_ids(batch)，对 MemoryStorage 返回与实际 insert_multiple 一样的编号列表。"
            "只需处理可深拷贝的存量、无重复合法的显式编号及普通映射列表。"
            "空批次返回空列表，非法元素如 None 仍应抛出 ValueError。成功或失败都不得改变原表记录、查询缓存及后续编号。"
            "保持正常写入行为，不考虑并发。"
        )
        q1 = "你怎样在遵循既有编号规则的同时避免预览产生副作用？说明自己的方案、取舍与核对依据。"
        a1 = "我在 preview_ids 里浅拷贝表保留当前编号状态，深拷贝存储和查询缓存，调用副本的 insert_multiple 复用已有显式编号处理。原表不消耗编号。代价是拷贝开销，我从冻结代码中的副本赋值和公开测试的下次编号核对了这一点。"
        anchors = [
            "保持当前表的编号语义又避免消耗原始编号",
            "说明实际方案如何隔离存储、编号及缓存以及代价",
        ]
        verification = "我在修改前后运行公开测试，新表预览两条应为 [1,2]，表长为 0，下一次插入仍得 1。测试从失败变为通过。仅顺序生成也能过这个样例，补测普通记录、显式 8、普通记录混排应返回 [1,8,9] 且下一条真实插入为 1。"
    first += " 从 tinydb/table.py 开始且只可修改这个文件，可运行 tests/test_public.py 对应的公开测试。"

    def mark(key, points, text, ref):
        return Mark(
            key=key,
            points=points,
            anchor=text,
            refs=[ref],
            evidence_required=key in ("check", "coverage"),
        )

    questions = [
        Question(
            title="实现依据",
            body=q1,
            reference=a1,
            marks=[
                mark("goal", 4, anchors[0], "batch"),
                mark("choice", 4, anchors[1], "update"),
                mark("check", 2, "根据本人编辑或实际运行记录说明核对过程", "next"),
            ],
        ),
        Question(
            title="验证与局限",
            body="说明你做过的验证、其局限，以及如何用一个有预期结果的新场景排除错误实现。",
            reference=verification,
            marks=[
                mark("coverage", 4, "说明实际执行的公开场景及其验证的行为", "batch"),
                mark("risk", 3, "指出能通过公开测试但遗漏的有效业务边界", "next"),
                mark("followup", 3, "给出可区分错误实现的操作与正确编号", "update"),
            ],
        ),
    ]

    def loc(start, end, text):
        return SourceLine(path=path, start=start, end=end, quote=text)

    delta = int(bug)
    return Draft(
        kind=kind,
        title=title,
        fields=fields,
        sources={
            "batch": loc(179 + delta, 231 + delta, "def insert_multiple"),
            "next": loc(744 + 40 * delta, 775 + 40 * delta, "def _get_next_id"),
            "update": loc(
                818 + 40 * delta, 851 + 40 * delta, "self._storage.write(tables)"
            ),
        },
        first=first,
        questions=questions,
        tests=plan,
    )


def prepare(engine, base, repo, kind):
    version, plan, rule, spec, path, partial, reference = examples.bundle(
        engine, base, repo, kind
    )
    draft = trial_draft(kind, plan, path, version)
    controls = {"partial": {path: partial}, "reference": {path: reference}}
    compiled = compile_draft(
        draft,
        "msiemens/tinydb",
        version,
        spec,
        rule["baseline"],
        control_hashes={k: digest(files_hash(v)) for k, v in controls.items()},
    )
    assert compiled.objective == rule
    results = verification.controls(
        compiled, rule["baseline"], controls, os.environ["SANDBOX_DOCKER_URL"]
    )
    print("measured", [r["score"] for r in results], flush=True)
    return compiled, controls, results


def trial_import(case, admin, compiled, results):
    task = (
        admin.post(probe.ROOT, json={"request_key": uuid4().hex})
        .raise_for_status()
        .json()["id"]
    )
    url = f"{probe.ROOT}/{task}/items"
    scores = [result["score"] for result in results]
    review = (
        "隔离试考手工对照题。已核对固定源码、阶段划分与分值。未实现、部分实现、参考实现的实测客观分依次为 "
        + str(scores)
        + "。仅用于验证考试流程。"
    )
    raw = pack(compiled, task, "q1", review)
    meta, sha = read_package(raw)
    assert raw == pack(compiled, task, "q1", review)
    version = question_version_id(sha)
    pending = admin.post(url, content=raw).raise_for_status().json()
    assert pending["binding_status"] == "pending" and not pending["selectable"]

    def binder(db, app, m, fingerprint, data):
        assert (m, fingerprint, data) == (meta, sha, raw)
        return compiled.bind_checked(db, app, m, fingerprint)

    with patch("app.admin.authoring.bind_import", binder):
        ready = admin.post(url, content=raw).raise_for_status().json()
    assert ready["selectable"] and ready["question_version_id"] == version, ready[
        "message"
    ]
    assert admin.get(url + "/q1/package").raise_for_status().content == raw
    case.resources.specs.clear()
    case.flow.questions.items.clear()
    print("trial archive", version, compiled.spec.image_ref, flush=True)
    return version


def submit(client, compiled, changes):
    api = "/api/v2/"

    def read(endpoint, **params):
        return client.get(api + endpoint, params=params).raise_for_status().json()

    def advance(path):
        return (
            client.post(
                api + path,
                json={
                    "request_key": uuid4().hex,
                    "expected_state_version": read("attempts/current")["state_version"],
                },
            )
            .raise_for_status()
            .json()
        )

    current = read("attempts/current")
    state = advance("attempts/" + current["attempt_id"] + "/prepare")
    assert not state["error_code"], state["error_code"]
    stage = "stages/" + state["current_stage"]["id"]
    state = advance(stage + "/start")
    assert not state["error_code"], state["error_code"]
    first = "phases/" + state["current_phase"]["id"]
    assert state["current_phase"]["public_test_profile"] == PROFILE
    assert set(state["capabilities"]) == {
        "read_repository",
        "write_repository",
        "use_agent",
        "use_terminal",
    }
    assert read(first + "/questions")["items"] == compiled.phases["coding"]
    assert client.get(api + first + "/answers").status_code == 403
    assert read(first + "/agent/conversations")["items"] == []
    files = read(first + "/files")["files"]
    baseline = compiled.objective["baseline"]
    assert len(files) == len(baseline)
    assert {f["path"] for f in files if not f["readonly"]} == set(
        compiled.spec.writable
    )
    initial = {p: read(first + "/file", path=p) for p in compiled.spec.files}
    assert {p: d["content"] for p, d in initial.items()} == baseline
    assert client.get(
        api + first + "/file", params={"path": "QUESTION.md"}
    ).status_code in (403, 422)
    assert (
        client.post(
            api + first + "/test-run", json={"command": "unauthorized"}
        ).status_code
        == 422
    )

    def save(phase, path, text):
        return client.put(
            api + phase + "/file",
            json={
                "path": path,
                "expected_version": initial[path]["version"],
                "content": text,
            },
        )

    assert save(first, PUBLIC_PATH, "changed").status_code == 403

    def check(expected):
        result = (
            client.post(api + first + "/test-run", json={}).raise_for_status().json()
        )
        print(
            "public",
            result["status"],
            result["exit_code"],
            result["evidence_recorded"],
            flush=True,
        )
        assert (
            result["exit_code"] == expected
            and result["evidence_recorded"]
            and "Ran 1 test" in result["output"]
        ), result["output"][:500]

    check(1)
    for path, text in changes.items():
        save(first, path, text).raise_for_status()
        assert save(first, path, text).status_code == 409
    check(0)
    state = advance(first + "/finish")
    assert not state["error_code"], state["error_code"]
    frozen = "phases/" + state["current_phase"]["id"]
    assert state["current_phase"]["public_test_profile"] is None
    assert set(state["capabilities"]) == {
        "read_frozen_code",
        "read_repository",
        "edit_answers",
    }
    assert read(frozen + "/questions")["items"] == compiled.phases["interview"]
    assert client.post(api + frozen + "/test-run", json={}).status_code == 403
    assert client.get(api + frozen + "/agent/conversations").status_code == 403
    for path, text in changes.items():
        assert read(frozen + "/file", path=path)["content"] == text
        assert save(frozen, path, "late").status_code == 403
        assert save(first, path, "late").status_code in (403, 404, 409)
    answers = {}
    for index, q in enumerate(compiled.draft.questions, 1):
        key = "q" + str(index)
        answers[key] = q.reference
        client.put(
            api + frozen + "/answers/" + key,
            json={"value": answers[key], "expected_revision": 0},
        ).raise_for_status()
    receipt = advance(stage + "/submit")
    assert read(stage + "/submission")["content_sha256"] == receipt["content_sha256"]
    print("sealed", receipt["content_sha256"], flush=True)
    return receipt, answers


def mark(case, admin, session, receipt, version, compiled, answers, changes, expected):
    root = "/api/v1/admin/r2/submissions/" + receipt["id"]
    marking = root + "/four-stage/"

    def materials():
        return admin.post(marking + "materials").raise_for_status().json()

    for _ in range(2):
        assert r2_marking_worker.sweep(case.app, session_id=session) == 1
        sealed = materials()
        meta = sealed["metadata"]
        assert meta["question_version_id"] == version
        assert meta["objective_sha256"] == compiled.objective["fingerprint"]
        assert meta["marking_rule_hash"] == compiled.rule.fingerprint
        assert sealed["questions"] == compiled.phases["interview"]
        assert sealed["task_prompts"][0]["body"] == compiled.draft.first
        assert sealed["answers"] == answers
        assert {f["path"]: f["content"] for f in sealed["files"]} == {
            **compiled.objective["baseline"],
            **changes,
        }
        components = sealed["components"]
        print(
            "worker",
            {k: c.get("status") for k, c in components.items() if isinstance(c, dict)},
            flush=True,
        )
        answer = components["answers"]
        print("attempts", answer.get("attempts", []), flush=True)
        if answer["status"] != "retryable":
            break
    objective = components["objective"]
    assert (
        objective["status"] == "completed" and objective["score"] == expected["score"]
    )
    assert objective["rule_sha256"] == compiled.objective["fingerprint"]
    assert (
        admin.post(root + "/evaluate").raise_for_status().json()["score"]
        == objective["score"]
    )
    assert answer["status"] == "suggested" and not answer["suggestion"]["review_note"]
    marks = sealed["fixed_answers"]
    assert marks and 14 <= sum(marks.values()) <= 20
    for question in answer["suggestion"]["questions"]:
        for mark in question["marks"]:
            assert (
                mark["answer_quote"]
                and mark["answer_quote"] in answers[question["question_id"]]
            )
            if mark["criterion_id"] in ("check", "coverage"):
                assert mark["evidence"]
    assert r2_marking_worker.sweep(case.app, session_id=session) == 0
    # Process suggestions are an explicit examiner action, independent of the worker.
    proposal = admin.post(marking + "suggest-process").raise_for_status().json()
    sealed = materials()
    assert proposal == sealed["components"]["process"]
    process = proposal.get("suggestion") or {}
    assert process.get("score") is not None and process.get("evidence")
    print(
        "verified objective",
        objective["score"],
        "interview",
        sum(marks.values()),
        "process suggestion",
        process["score"],
        flush=True,
    )
    body = {
        "revision": sealed["revision"],
        "scores": {"process.total": process["score"]},
        "reason": "隔离试考核对修改和前后运行记录后采纳过程建议",
    }
    bad = {**body, "scores": {**body["scores"], "q1.goal": 0}}
    assert admin.post(marking + "review", json=bad).status_code == 422
    result = admin.post(marking + "review", json=body).raise_for_status().json()
    assert result["raw"] == round(
        objective["score"] + sum(marks.values()) + process["score"], 2
    )
    total = result["final"]
    admin.post(
        marking + "publish",
        json={"revision": materials()["exam"]["revision"], "confirm": True},
    ).raise_for_status()
    assert materials()["exam"]["publication"]["total"] == total
    assert admin.post(marking + "review", json=body).status_code == 409
    assert r2_marking_worker.sweep(case.app, session_id=session) == 0
    print("published and locked", total, flush=True)


def run(base, repo, kinds):
    url = get_database_url()
    if (
        not __debug__
        or os.getenv("VIBEEVAL_PHASE0_LIVE") != "1"
        or os.getenv("VIBEEVAL_TEST_EXAMINER_ROOMS") != "1"
        or url.host != "127.0.0.1"
        or url.query
        or not os.environ.get("SANDBOX_DOCKER_URL", "").startswith("unix:///")
        or not load_settings().api_key
    ):
        raise RuntimeError(
            "opt in with an isolated local test DB, Docker and model proxy"
        )
    case = probe.integration.BindingTests()
    try:
        case.setUp()
        with closing(
            docker.DockerClient(base_url=os.environ["SANDBOX_DOCKER_URL"])
        ) as engine:
            sandbox = StageSandboxAdapter(engine, "phase0-runsc")
            sandbox.settings = (None, sandbox.backend_ref)
            case.resources.sandbox = sandbox
            case.resources.settings = load_settings()
            case.resources.client = None
            owner = "code_" + uuid4().hex[:12]
            accounts = case.app.state.auth.accounts
            accounts[owner] = dict(accounts["author"])
            admin = case.admin_client(owner)
            for kind in kinds:
                print(kind, flush=True)
                compiled, controls, results = prepare(engine, base, repo, kind)
                version = trial_import(case, admin, compiled, results)
                client, session = case.admit(admin, version)
                receipt, answers = submit(client, compiled, controls["reference"])
                mark(
                    case,
                    admin,
                    session,
                    receipt,
                    version,
                    compiled,
                    answers,
                    controls["reference"],
                    results[2],
                )
    finally:
        case.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--git-dir", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument(
        "--kind", choices=["feature_extension", "bug_fix"], action="append"
    )
    args = parser.parse_args()
    run(args.image, args.git_dir, args.kind or ["feature_extension", "bug_fix"])
