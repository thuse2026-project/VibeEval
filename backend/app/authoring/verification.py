"""Evidence the authoring and review models cannot write themselves."""

import json

from app.authoring import sources
from app.authoring.images import files_hash, validate_files
from app.exam_flow.types import digest
from app.grading import datasette
from app.grading import python_scenarios as scenarios


def observations(checks, files, image, docker_url):
    """Run a closed set of source claims, without entering the scoring path."""
    validate_files(files, ())
    if not checks or len(checks) > 20 or len({c.key for c in checks}) != len(checks):
        raise ValueError("需要 1 至 20 条不同的验证")
    for check in checks:
        check.check_modules(files)

    def run(channel):
        rows = []
        for c in checks:
            steps = [step.model_dump() for step in c.steps]
            result = channel.call("observe", "claim", steps=steps)
            if (
                not isinstance(result, dict)
                or set(result) != {"observations"}
                or len(scenarios.encode(result)) > 32768
            ):
                raise ValueError("没有得到完整观测")
            rows.append(
                dict(
                    key=c.key,
                    plan=digest(c.model_dump()),
                    actual=result["observations"],
                    matches=scenarios.encode(result)
                    == scenarios.encode({"observations": c.expected}),
                )
            )
        return {"status": "completed", "checks": rows}

    return datasette.evaluate(
        [dict(path=k, content=v) for k, v in files.items()],
        {"baseline": files, "writable": []},
        image,
        docker_url,
        runner=run,
        worker=scenarios.DRIVER,
    )


def _conflicts(checks, report, predictions):
    keys = [c.key for c in checks]
    if (
        not isinstance(report, dict)
        or report.get("status") != "completed"
        or not isinstance(report.get("checks"), list)
        or any(not isinstance(row, dict) for row in report["checks"])
        or [row.get("key") for row in report["checks"]] != keys
        or not isinstance(predictions, dict)
        or set(predictions) != set(keys)
    ):
        raise ValueError("实测记录或独立推演不完整")
    for check, row in zip(checks, report["checks"], strict=True):
        actual = row.get("actual")
        expected_matches = scenarios.encode(actual) == scenarios.encode(check.expected)
        if (
            row.get("plan") != digest(check.model_dump())
            or not isinstance(actual, list)
            or len(actual) != len(check.expected)
            or row.get("matches") is not expected_matches
        ):
            raise ValueError("检查与实测记录不匹配，请重新验证 " + check.key)
        blind_matches = scenarios.encode(actual) == scenarios.encode(
            predictions[check.key]
        )
        if not expected_matches or not blind_matches:
            yield check, actual, expected_matches, blind_matches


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


def revision_issues(doc, report, predictions):
    """Explain a failed check without presenting a blind guess as a repair target."""
    numbers = {case.key: i for i, q in enumerate(doc.questions, 1) for case in q.checks}
    checks = [case for q in doc.questions for case in q.checks]
    issues = []
    for case, actual, matched, blind_ok in _conflicts(checks, report, predictions):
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
            if not blind_ok:
                message += "。独立推演也与实测不符"
        issues.append(
            dict(
                question=number,
                key=case.key,
                steps=digest(case.model_dump()["steps"]),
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
        same = [c for c in checks if digest(c["steps"]) == issue["steps"]]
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
