"""Evidence the authoring and review models cannot write themselves."""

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


def compare_independent(checks, report, predictions):
    """Blind answers are immutable before revealing proposed marking criteria."""
    keys = [c.key for c in checks]
    if (
        report.get("status") != "completed"
        or [row["key"] for row in report.get("checks", [])] != keys
        or set(predictions) != set(keys)
    ):
        raise ValueError("实测记录或独立推演不完整")
    for check, row in zip(checks, report["checks"], strict=True):
        if (
            row["plan"] != digest(check.model_dump())
            or row.get("matches") is not True
            or len(
                {
                    scenarios.encode(x)
                    for x in (check.expected, row["actual"], predictions[check.key])
                }
            )
            != 1
        ):
            raise ValueError("实测、独立推演与评分依据不一致，请核实 " + check.key)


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
