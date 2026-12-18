"""Conservative, objective checks on explicit scoped examiner instructions.

These checks only cover facts with an unambiguous representation. They never
supply missing values or replace independent review of the text and intent.
"""

import ast
import re

_DIGITS = "零一二三四五六七八九十"
_COUNT = r"(?<![0-9零一二三四五六七八九十两])([0-9]{1,3}|[零一二三四五六七八九十两])"
_LENGTHS = [
    re.compile(r"(?:长度为|长度是|长度等于)\s*" + _COUNT + r"\s*的?(?:列表|数组)"),
    re.compile(
        _COUNT + r"\s*(?:个|项|条|组|行|笔)[\w -]{0,24}?(?:组成|构成)的(?:列表|数组)"
    ),
    re.compile(
        r"(?:列表|数组)(?:中|里)?(?:恰好|必须|只有|只含|固定为|长度为)\s*"
        + _COUNT
        + r"(?:个|项|条|行|组|\b)"
    ),
]
_FLEXIBLE = re.compile(
    r"至少|至多|不超过|不多于|不低于|不小于|不少于|大于|小于|最多|最少|约|或者|任选|到\s*\d+|[~～至或]"
)


def lengths(text):
    """Ignore bounds, alternatives and ambiguous multi-list instructions."""
    found = set()
    for sentence in re.split(r"[，,。；;！？\n]", text):
        if _FLEXIBLE.search(sentence):
            continue
        for pattern in _LENGTHS:
            for match in pattern.finditer(sentence):
                n = match[1].replace("两", "二")
                found.add(int(n) if n.isdigit() else _DIGITS.index(n))
    return found


def for_question(data, n):
    decision = data.get("decision") or {}
    if decision.get("question") != n or not decision.get("amend"):
        return {}
    text = decision.get("text", "")
    rules = {}
    sizes = lengths(text)
    if len(sizes) == 1:
        rules["input_list_length"] = next(iter(sizes))
    if data["kind"] == "repository_understanding":
        weights = re.findall(r"(?<![\d.])(\d{1,2})\s*分(?!钟|之)", text)
        # Only an explicit, complete allocation can constrain the rubric.
        if (
            2 <= len(weights) <= 4
            and sum(map(int, weights)) == 20
            and min(map(int, weights)) > 0
            and not re.search(
                r"扣|不超过|最多|至少|酌情|或|原来|原先|从\s*\d+\s*分", text
            )
        ):
            rules["mark_points"] = sorted(map(int, weights))
    return rules


def list_sizes(value):
    if isinstance(value, list):
        if not any(
            isinstance(v, dict) and ("$ref" in v or "$symbol" in v) for v in value
        ):
            yield len(value)
        for v in value:
            yield from list_sizes(v)
    if isinstance(value, dict):
        for v in value.values():
            yield from list_sizes(v)


def input_sizes(cases):
    # Inspect literal arguments, never expected outputs or synthetic
    # one-element wrappers used by the read-only observation primitive.
    for case in cases:
        for step in case.steps:
            for value in (*step.args, *step.kwargs.values()):
                yield from list_sizes(value)


def code_sizes(body):
    for source in re.findall(
        r"\x60\x60\x60(?:python|py)?[ \t]*\r?\n(.*?)\x60\x60\x60", body, re.S | re.I
    ):
        try:
            tree = ast.parse(source.strip())
        except (SyntaxError, RecursionError, OverflowError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.List) and all(
                not isinstance(v, (ast.Starred, ast.Call)) for v in node.elts
            ):
                yield len(node.elts)


def require_size(number, desired, sizes, label):
    values = set(sizes)
    if desired is not None and len(values) == 1 and desired not in values:
        raise ValueError(
            f"第 {number} 问考官指定列表长度为 {desired}，{label}中实际为 {next(iter(values))}。"
            "请严格按考官原话调整数量，不能沿用旧建议中的其他数量。"
        )


def check_examples(data, number, cases):
    rule = for_question(data, number)
    if "input_list_length" in rule:
        require_size(number, rule["input_list_length"], input_sizes(cases), "用例输入")


def check_document(data, doc):
    for number, question in enumerate(doc.questions, 1):
        rule = for_question(data, number)
        if "input_list_length" in rule:
            check_examples(data, number, question.checks)
            require_size(
                number, rule["input_list_length"], code_sizes(question.body), "题面示例"
            )
        points = rule.get("mark_points")
        if points and sorted(m.points for m in question.marks) != points:
            raise ValueError(
                f"第 {number} 问须按考官原话分配评分点，分值为 {points}，请核对各项含义"
            )
