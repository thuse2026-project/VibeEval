"""Match printed variables and explicit marking claims to declared calls.

Only reason about simple, observed strings. Never execute a prose fragment,
assume the state of a mutable object, or infer what an unobserved call returns.
"""

import ast
import re

from app.authoring import call_notation
from app.grading.python_scenarios import Scenario, encode


def printed_name(step):
    if step.target != "getitem" or len(step.args) != 2:
        return None
    box, key = step.args
    if (
        isinstance(box, list)
        and len(box) == 1
        and type(key) is int
        and key == 0
        and isinstance(box[0], dict)
        and set(box[0]) == {"$ref"}
    ):
        return box[0]["$ref"]
    return None


def strings(case, outputs):
    """Map only direct prints of a saved string. Omit inconsistent reads."""
    values = {}
    steps = (step for step in case.steps if not step.store)
    for step, item in zip(steps, outputs, strict=True):
        name = printed_name(step)
        if name:
            value = item.get("value")
            if (
                not isinstance(value, str)
                or len(value) > 100
                or values.setdefault(name, value) != value
            ):
                values[name] = None
    return {name: value for name, value in values.items() if value is not None}


def _calls(case):
    """Link a saved result to its input and the source of any observed argument."""
    observed = strings(case, case.expected)
    stored = {s.store: s for s in case.steps if s.store}
    steps = (step for step in case.steps if not step.store)
    for idx, (step, item) in enumerate(zip(steps, case.expected, strict=True), 1):
        call = stored.get(printed_name(step), step)
        if (
            call.target.startswith("$")
            or "." not in call.target
            or call.kwargs
            or not isinstance(item.get("value"), str)
        ):
            continue
        inputs = []
        origins = {}
        for i, arg in enumerate(call.args):
            if (
                isinstance(arg, dict)
                and set(arg) == {"$ref"}
                and arg["$ref"] in observed
            ):
                name = arg["$ref"]
                inputs.append(observed[name])
                source = stored.get(name)
                if source and len(source.args) == 1 and isinstance(source.args[0], str):
                    origins[i] = source.args[0]
            else:
                inputs.append(arg)
        if any(isinstance(v, (dict, list)) for v in inputs):
            continue
        yield call.target, inputs, item["value"], origins, idx


_CLAIM = re.compile(
    r"(?:^|[；。;，、]\s*)\s*\x60([a-zA-Z][\w.]*\([^()\x60\n]{1,180}\))\x60"
    r"\s*(?:返回(?:值为)?|得到|输出(?:为)?|结果为)\s*\x60([a-zA-Z0-9_./-]{1,100})\x60"
)


def marking_conflict(question):
    """Identify positive, literal grading claims, never general explanations."""
    calls = [
        (case.key, *row)
        for raw in question.get("checks", [])
        for case in [Scenario.model_validate(raw)]
        for row in _calls(case)
    ]
    for mark in question.get("marks", []):
        for claim, value in _CLAIM.findall(mark["anchor"]):
            try:
                expr = ast.parse(claim, mode="eval").body
                if not isinstance(expr, ast.Call) or expr.keywords:
                    continue
                name = call_notation.path(expr.func)
                args = [call_notation.value(arg, references=False) for arg in expr.args]
            except (ValueError, SyntaxError, RecursionError, OverflowError):
                continue
            matches = [
                row for row in calls if name in (row[1], row[1].rsplit(".", 1)[-1])
            ]
            if len({row[1] for row in matches}) != 1:
                continue
            direct = [row for row in matches if encode(row[2]) == encode(args)]
            if direct:
                if value not in {row[3] for row in direct}:
                    return f"评分项 {mark['key']} 写的返回值与 {direct[0][0]} 输出 {direct[0][-1]} 的同参数调用不符，请核实完整调用和判分结论。"
                continue
            for key, _, inputs, result, origins, idx in matches:
                if result != value:
                    continue
                for i, original in origins.items():
                    if original != inputs[i] and encode(args) == encode(
                        [*inputs[:i], original, *inputs[i + 1 :]]
                    ):
                        return (
                            f"评分项 {mark['key']} 使用了处理前的输入。"
                            f"{key} 输出 {idx} 对应调用的第 {i+1} 个参数是上一步得到的 {inputs[i]!r}。"
                            "按实际赋值核对题面、参考答案、试考作答与判分依据。"
                        )
    return None
