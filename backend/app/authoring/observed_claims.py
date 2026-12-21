"""Corroborate direct claims against the executed statements.

A narrow check for an unambiguous expression, scope and value. It is not
semantic approval. Unlabelled statements, repeated expressions with different
values, hypothetical inputs and explanations still require independent review.
"""

import ast
import re

from app.exam_flow.types import digest


def completions(code, origins):
    """Proof of normal completion only for a straight-line try/except.

    Every handler must start with a mandatory observation. If program
    execution succeeded and none of those sites ran, the protected call
    completed without an exception. Nested or optional calls are excluded.
    """
    if not origins:
        return []
    seen = {o["line"] for o in origins}
    result = []
    for statement in ast.parse(code).body:
        if not (
            isinstance(statement, ast.Try)
            and len(statement.body) == 1
            and statement.handlers
            and not statement.orelse
            and not statement.finalbody
        ):
            continue
        inner = statement.body[0]
        if not (isinstance(inner, ast.Expr) and isinstance(inner.value, ast.Call)) or (
            isinstance(inner.value.func, ast.Name) and inner.value.func.id == "print"
        ):
            continue
        heads = [h.body[0] for h in statement.handlers]
        if all(
            isinstance(h, ast.Expr)
            and isinstance(h.value, ast.Call)
            and isinstance(h.value.func, ast.Name)
            and h.value.func.id == "print"
            and h.lineno not in seen
            for h in heads
        ):
            result.append(dict(line=inner.lineno, expression=ast.unparse(inner.value)))
    return result


def direct_facts(case, observed):
    origins = observed.get("origins")
    if case.get("protocol") != "python-v2" or not origins:
        return
    code = case["python"]
    tree = ast.parse(code)
    printed = {
        node.lineno: node.value.args[0]
        for node in tree.body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
        and node.value.func.id == "print"
        and len(node.value.args) == 1
    }
    for link, actual in zip(origins, observed["actual"], strict=True):
        if expression := printed.get(link["line"]):
            yield ast.unparse(expression), actual
    for normal in completions(code, origins):
        yield normal["expression"], {"normal": True}


# Only literal, directly attributed assertions. No fuzzy extraction of
# numbers elsewhere in the text, scores, suggestions, or quoted alternatives.
_LITERAL = re.compile(
    r"^\s*(?:的(?:值|返回值|结果|长度))?\s*(?:应为|为|是|返回|得到|=(?!=))\s*"
    + r"[\x60]?(True|False|None|真|假|-?\d{1,16})[\x60]?(?=\s*(?:$|[，。；;,.、:：）)\n]))"
)
_RAISE = re.compile(
    r"^\s*(?:调用)?(?:将|会|应|仍|必然|直接|一定|实际)*抛(?:出)?\s*(?:什么|哪|何|[A-Za-z\x60])"
)
_INLINE = re.compile(r"[\x60]([^\x60\n]{1,240})[\x60]")


def receiver(value):
    """Return the root of a named method chain without evaluating anything."""
    while isinstance(value, (ast.Call, ast.Attribute)):
        value = value.func if isinstance(value, ast.Call) else value.value
    return value if isinstance(value, ast.Name) else None


def instance_conflicts(part, cases):
    """Spot the same public assignment run on a separately initialized object.

    Require matching target, arguments and call chain, and independently
    bound roots. Aliases, repeated stores and multi-case scopes are ambiguous.
    """
    if len(cases) != 1 or cases[0].get("protocol") != "python-v2":
        return []
    tree = ast.parse(cases[0]["python"])
    counts = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            counts[n.id] = counts.get(n.id, 0) + 1

    def target(n):
        if isinstance(n, ast.Assign) and len(n.targets) == 1:
            name = n.targets[0]
            if isinstance(name, ast.Name) and counts.get(name.id) == 1:
                return name.id
        return None

    bound = {key: n for n in tree.body if (key := target(n))}
    result = []
    for match in _INLINE.finditer(part.get("body") or ""):
        text = match.group(1).strip()
        if "=" not in text:
            continue
        try:
            nodes = ast.parse(text).body
        except (SyntaxError, ValueError, RecursionError, OverflowError):
            continue
        if len(nodes) != 1 or not (actual := bound.get(target(nodes[0]))):
            continue
        public = nodes[0]
        seen, ran = receiver(public.value), receiver(actual.value)
        if not seen or not ran or seen.id == ran.id:
            continue
        left, right = bound.get(seen.id), bound.get(ran.id)
        if not (
            left
            and right
            and isinstance(left.value, ast.Call)
            and isinstance(right.value, ast.Call)
            and left.lineno < actual.lineno
            and right.lineno < actual.lineno
            and ast.dump(left.value.func) == ast.dump(right.value.func)
        ):
            continue
        seen.id = ran.id
        if ast.dump(public) == ast.dump(actual):
            result.append(
                f"题面 `{text}` 与实测 `{ast.unparse(actual)}` 使用不同的初始化对象。"
            )
    if result:
        result.append(
            "请按验证程序写明各对象的初始化和后续查询，逐步核对对应状态，同步题面、参考答案、评分点和试考作答。"
        )
    return result


def conflicts(document, report):
    rows = {v["key"]: v for v in report.get("checks", []) if v.get("origins")}
    if not rows:
        return {}
    issues = {}
    for i, part in enumerate(document["questions"], 1):
        lookup = {}
        for case in part.get("checks", []):
            if not (row := rows.get(case["key"])):
                continue
            for expr, fact in direct_facts(case, row):
                lookup.setdefault(expr, []).append(fact)
        found = instance_conflicts(
            part, [case for case in part.get("checks", []) if case["key"] in rows]
        )
        if not lookup and not found:
            continue
        for field in ("sample", "reference", "body"):
            text = part.get(field) or ""
            for match in _INLINE.finditer(text):
                expr = match.group(1)
                label = match.group(0)
                if (
                    expr not in lookup
                    or len(lookup[expr]) != 1
                    or text.count(label) > 1
                    or part["body"].count(label) > 1
                ):
                    continue
                if re.search(
                    r"(?:如果|若|假设|误以为|错误|可能|例如|哪怕|即使|当)[^。；\n]{0,40}$",
                    text[: match.start()],
                ):
                    continue
                fact = lookup[expr][0]
                after = text[match.end() :]
                if _RAISE.match(after) and "raised" not in fact:
                    found.append(
                        f"`{expr}` 实测正常完成，未抛出异常。不能假定该调用失败。"
                    )
                elif (
                    field != "body"
                    and (literal := _LITERAL.match(after))
                    and "value" in fact
                    and type(fact["value"]) in (int, bool, type(None))
                ):
                    raw = literal[1]
                    if raw in ("真", "假"):
                        raw = "True" if raw == "真" else "False"
                    if raw != str(fact["value"]) and not re.match(
                        r"\.\d", after[literal.end() :]
                    ):
                        found.append(
                            f"`{expr}` 实测为 {fact['value']}，与材料中的 {raw} 冲突。"
                        )
        if found:
            issues[f"q{i}"] = f"第 {i} 问 · " + " ".join(dict.fromkeys(found))[:600]
    return issues


def proposal_conflicts(document, prepared):
    if not prepared or not prepared.get("origins"):
        return {}
    return conflicts(
        document,
        {
            "checks": [
                dict(key=k, origins=links, actual=prepared["actual"][k])
                for k, links in prepared["origins"].items()
            ]
        },
    )


def pending(data, proof):
    """Read-only recheck of a preexisting approval. It cannot grant permission."""
    if not (
        proof and data.get("document") and proof.evidence_hash == digest(proof.evidence)
    ):
        return None
    report = proof.evidence.get("behavior", {}).get("results") or {}
    problems = conflicts(data["document"], report)
    if problems:
        return dict(
            stage="explanation",
            issues=list(problems.values()),
            conflicts=problems,
            targets={k: [v] for k, v in problems.items()},
        )
