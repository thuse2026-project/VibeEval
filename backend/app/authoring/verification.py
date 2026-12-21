"""Evidence the authoring and review models cannot write themselves."""

import json
import re

from app.authoring import native, sources
from app.authoring.images import files_hash, validate_files
from app.exam_flow.types import digest
from app.grading import datasette
from app.grading import python_scenarios as scenarios


class InvalidCheck(ValueError):
    """The proposed setup is invalid. A failed sandbox is a different event."""


def _observe(case, files, image, docker_url):
    python = isinstance(case, native.PythonProbe)
    args = (
        {
            "python": case.python,
            "paths": {"/workspace/" + p: p for p in files if p.endswith(".py")},
        }
        if python
        else {"steps": [step.model_dump() for step in case.steps]}
    )

    def observe(channel):
        try:
            return channel.call("observe", "claim", **args)
        except datasette.CandidateFailure:
            if not python or not case.protocol:
                raise
            # The driver has already answered its health check. A program
            # timeout, process exit or malformed frame is never a result.
            raise InvalidCheck(
                f"{case.key} 程序超时、退出或输出过大，请缩小输入并检查递归和循环。"
            ) from None

    result = datasette.evaluate(
        [dict(path=k, content=v) for k, v in files.items()],
        {"baseline": files, "writable": []},
        image,
        docker_url,
        runner=observe,
        worker=native.driver(case) if python else scenarios.DRIVER,
    )
    proof = {}
    if python and isinstance(result, dict):
        if set(result) == {"setup_error", "line"}:
            error = result["setup_error"]
            if (
                not isinstance(error, str)
                or not re.fullmatch(scenarios.NAME, error)
                or type(result["line"]) is not int
            ):
                raise ValueError("无效的运行报告")
            line = result["line"]
            lines = case.python.splitlines()
            expr = lines[line - 1][:120] if 1 <= line <= len(lines) else ""
            if case.protocol and error == "UnserializableValue":
                raise InvalidCheck(
                    f"{case.key} 第 {line} 行 {expr} 输出了对象或过大结果。请观测对象的公开字段、"
                    "列表长度、是否同一个对象或 type(x).__name__；不要直接打印对象或对象列表。"
                )
            if case.protocol and error == "AttributeError":
                raise InvalidCheck(
                    f"{case.key} Python 第 {line} 行 AttributeError（{expr}）。"
                    "实际对象不支持该属性或方法。回到源码和已有成功调用核对，删除猜测的链式调用，保留最短路径，不把错误当成预期结果。"
                )
            if error == "UnrelatedOutput":
                raise InvalidCheck(
                    f"{case.key} 第 {line} 行 {expr} 未经过仓库实现。仅输出调用结果；如需对照，用 print(仓库结果 == 对照值)，勿单独输出内置运算。"
                )
            raise InvalidCheck(
                f"{case.key} Python 第 {line} 行 {error}（{expr}）。检查实际类型，预期异常放在 print 内，写入可用 print(operator.setitem(obj,key,value))。"
            )
        if "visits" in result:
            visits = result.pop("visits")
            try:
                native.check_visits(case, files, visits)
            except ValueError as exc:
                raise InvalidCheck(str(exc)) from None
            proof = dict(
                visits=visits,
                driver=digest(native.driver(case)),
                source=digest(files_hash(files)),
            )
            if not isinstance(result.get("observations"), list):
                raise InvalidCheck("原生 Python 输出数量不符")
            if case.protocol:
                proof["origins"] = result.pop("origins", None)
                try:
                    native.check_origins(
                        case, dict(**proof, actual=result["observations"])
                    )
                except ValueError as exc:
                    raise InvalidCheck(str(exc)) from None
            elif len(result["observations"]) != len(case.syntax()[2]):
                raise InvalidCheck("原生 Python 输出数量不符")
        elif "observations" in result:
            raise InvalidCheck("缺少原生 Python 运行证据")
    if isinstance(result, dict) and set(result) == {"setup_error"}:
        name = result["setup_error"]
        if not isinstance(name, str) or not re.fullmatch(scenarios.NAME, name):
            name = "未知错误"
        raise InvalidCheck(
            f"检查 {case.key} 未能完成准备（{name}）。请核对模块、对象来源、参数、可序列化的返回值及 store 步骤。"
        )
    if (
        not isinstance(result, dict)
        or set(result) != {"observations"}
        or len(scenarios.encode(result)) > 32768
        or not sources.safe_material(result)
    ):
        raise ValueError("没有得到完整、安全的观测")
    return result, proof


def measure_probe(probe, files, image, docker_url, guard, *, trace=None):
    """Freeze a measured baseline. This is never a delivery verification."""
    validate_files(files, ())
    probe.check_modules(files)
    guard()
    result, proof = _observe(probe, files, image, docker_url)
    if trace is not None and probe.protocol:
        trace[probe.key] = proof["origins"]
    try:
        return native.PythonCase.model_validate(
            {**probe.model_dump(), "expected": result["observations"]}
        )
    except ValueError as exc:
        raise InvalidCheck("检查输出不符合完整用例格式") from exc


def observations(checks, files, image, docker_url, *, guard=lambda: None):
    """Give each independent example a fresh filesystem and interpreter."""
    validate_files(files, ())
    if not checks or len(checks) > 20 or len({c.key for c in checks}) != len(checks):
        raise ValueError("需要 1 至 20 条不同的验证")
    for check in checks:
        check.check_modules(files)

    rows = []
    for case in checks:
        guard()
        result, proof = _observe(case, files, image, docker_url)
        rows.append(
            dict(
                key=case.key,
                **proof,
                plan=digest(case.model_dump()),
                actual=result["observations"],
                matches=scenarios.encode(result)
                == scenarios.encode({"observations": case.expected}),
            )
        )
    return {"status": "completed", "checks": rows}


def measured(checks, report):
    keys = [c.key for c in checks]
    if (
        not isinstance(report, dict)
        or report.get("status") != "completed"
        or not isinstance(report.get("checks"), list)
        or any(not isinstance(row, dict) for row in report["checks"])
        or [row.get("key") for row in report["checks"]] != keys
    ):
        raise ValueError("实测记录不完整")
    for check, row in zip(checks, report["checks"], strict=True):
        actual = row.get("actual")
        expected_matches = scenarios.encode(actual) == scenarios.encode(check.expected)
        if (
            (
                isinstance(check, native.PythonCase)
                and (
                    row.get("driver") != digest(native.driver(check))
                    or not row.get("visits")
                    or not row.get("source")
                )
            )
            or row.get("plan") != digest(check.model_dump())
            or not isinstance(actual, list)
            or len(actual) != len(check.expected)
            or any(
                not isinstance(v, dict)
                or (
                    set(v) != {"value"}
                    and not (
                        set(v) == {"raised"}
                        and isinstance(v["raised"], str)
                        and re.fullmatch(scenarios.NAME, v["raised"])
                    )
                )
                for v in actual
            )
            or row.get("matches") is not expected_matches
        ):
            raise ValueError("检查与实测记录不匹配，请重新验证 " + check.key)
        if isinstance(check, native.PythonCase):
            native.check_origins(check, row)
        yield check, actual, expected_matches


def _conflicts(checks, report, predictions, *, before_blind=False):
    if not before_blind and (
        not isinstance(predictions, dict) or set(predictions) != {c.key for c in checks}
    ):
        raise ValueError("实测记录或独立推演不完整")
    for check, actual, expected_matches in measured(checks, report):
        blind_matches = (
            None
            if before_blind
            else scenarios.encode(actual) == scenarios.encode(predictions[check.key])
        )
        if not expected_matches or blind_matches is False:
            yield check, actual, expected_matches, blind_matches


def disputed_observations(doc, checkpoint):
    """Display a rejected check separately from proof, without exposing a model session."""
    checks = [c for question in doc.questions for c in question.checks]
    predictions = checkpoint.get("predictions")
    try:
        disputes = list(_conflicts(checks, checkpoint.get("observations"), predictions))
        if not disputes or not all(matched for _, _, matched, _ in disputes):
            return []
        repeated = {
            c.key: actual
            for c, actual, _ in measured(
                [v[0] for v in disputes], checkpoint.get("repeat")
            )
        }
        rows = []
        for c, actual, _, _ in disputes:
            predicted = predictions[c.key]
            if (
                not isinstance(predicted, list)
                or len(predicted) != len(actual)
                or scenarios.encode(repeated[c.key]) != scenarios.encode(actual)
            ):
                return []
            rows.append(
                dict(
                    key=c.key,
                    predicted=predicted,
                    actual=actual,
                    repeated=repeated[c.key],
                )
            )
        return rows if sources.safe_material(rows) else []
    except (TypeError, KeyError, ValueError):
        return []


def compare_independent(checks, report, predictions):
    """Blind answers are immutable before revealing proposed marking criteria."""
    for check, *_ in _conflicts(checks, report, predictions):
        raise ValueError("实测、独立推演与评分依据不一致，请核实 " + check.key)


def _display(value):
    if not sources.safe_material(value):
        return "（已隐藏）"
    if isinstance(value, dict) and set(value) == {"value"}:
        value = value["value"]
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    return text if len(text) <= 120 else text[:117] + "…"


def revision_issues(doc, report, predictions, *, before_blind=False):
    """Explain a failed check without presenting a blind guess as a repair target."""
    numbers = {case.key: i for i, q in enumerate(doc.questions, 1) for case in q.checks}
    checks = [case for q in doc.questions for case in q.checks]
    issues = []
    for case, actual, matched, blind_ok in _conflicts(
        checks, report, predictions, before_blind=before_blind
    ):
        number = numbers[case.key]
        title = f"第 {number} 问 · {case.name}"
        if matched:
            message = (
                title + "：草稿预期与实测一致，独立推演有误。保留该预期，重新核验源码。"
            )
        else:
            changes = [
                f"输出 {i} 预期 {_display(old)}，实测 {_display(new)}"
                for i, (old, new) in enumerate(
                    zip(case.expected, actual, strict=True), 1
                )
                if scenarios.encode(old) != scenarios.encode(new)
            ]
            message = title + "：请修订草稿。" + "。".join(changes[:4])
            if len(changes) > 4:
                message += f"。另有 {len(changes) - 4} 项不同"
            if blind_ok is False:
                message += "。独立推演也与实测不符"
        issues.append(
            dict(
                question=number,
                key=case.key,
                steps=digest(native.program(case.model_dump())),
                observed=digest(actual),
                # Only short, safe values can be offered for an explicit scoped repair.
                replacement=(
                    actual
                    if not matched
                    and len(scenarios.encode(actual)) <= 1400
                    and sources.safe_material(actual)
                    else None
                ),
                revise=not matched,
                message=message,
            )
        )
    return issues


def repair_values(issues, question):
    """Offer the entire measured correction for this question, or none of it."""
    changes = {
        issue["key"]: issue["replacement"]
        for issue in issues
        if issue["question"] == question and issue["revise"]
    }
    return changes if all(changes.values()) else {}


def require_correction(document, issues, question):
    """Reject repeats of a disproved result. This never certifies the new draft."""
    for issue in issues:
        number = issue["question"]
        if question and question != number:
            continue
        checks = document["questions"][number - 1]["checks"]
        same = [c for c in checks if digest(native.program(c)) == issue["steps"]]
        if not same and not any(c["key"] == issue["key"] for c in checks):
            raise ValueError(
                f"第 {number} 问不能删去有分歧的检查 {issue['key']}。调整操作时请沿用原检查编号。"
            )
        if any(digest(c["expected"]) != issue["observed"] for c in same):
            raise ValueError(
                f"第 {number} 问 {issue['key']} 的相同调用仍与实测不符。"
                "请同时修正检查预期、参考答案、试考作答和评分点。" + issue["message"]
            )


def controls(compiled, files, variants, docker_url):
    """Evaluate exactly the archived partial and reference variants, off-host."""
    if files_hash(files) != compiled.release["source"]["files"]:
        raise ValueError("试考源码与版本不符")
    writable = set(compiled.spec.writable)
    if set(variants) != {"partial", "reference"} or any(
        not v or not set(v) <= writable for v in variants.values()
    ):
        raise ValueError("对照实现只能修改许可文件")
    if {k: digest(files_hash(v)) for k, v in variants.items()} != compiled.release[
        "controls"
    ]:
        raise ValueError("对照实现已改变")
    results = []
    for changes in ({}, variants["partial"], variants["reference"]):
        current = {**files, **changes}
        validate_files(current, writable)
        recorded = {}

        def audit(case, response):
            summary = scenarios.encode(response)
            if len(summary) > 1400 or not sources.safe_material(response):
                recorded[case] = {"sha256": digest(response), "omitted": True}
            else:
                recorded[case] = response

        results.append(
            scenarios.evaluate(
                [dict(path=k, content=v) for k, v in current.items()],
                compiled.objective,
                compiled.spec.image_ref,
                docker_url,
                audit=audit,
            )
        )
        results[-1]["observations"] = recorded
    try:
        scenarios.controls(compiled.draft.tests, results)
    except ValueError as exc:
        # Show the examiner exactly where the candidate oracle disagreed.
        misses = [g["key"] for g in results[2].get("groups", []) if not g["passed"]]
        examples = [
            key + " 实测 " + scenarios.encode(results[2]["observations"].get(key))[:350]
            for key in misses[:3]
        ]
        raise ValueError("。".join([str(exc), *examples])) from None
    return results
