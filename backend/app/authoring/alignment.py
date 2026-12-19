"""Match printed variables and explicit marking claims to declared calls.

Only reason about simple, observed strings. Never execute a prose fragment,
assume the state of a mutable object, or infer what an unobserved call returns.
"""

import ast
import re

from app.authoring import call_notation
from app.authoring.native import PythonCase, scenario
from app.grading.python_scenarios import encode


def input_conflicts(doc):
    """Compare unambiguous literal calls. Never evaluate text or infer variable values."""
    if doc.kind != "repository_understanding":
        return {}
    conflicts = {}
    for number, question in enumerate(doc.questions, 1):
        if len(question.checks) != 1 or len(question.checks[0].steps) != 1:
            continue
        step = question.checks[0].steps[0]
        if step.store or "." not in step.target or "$" in step.target:
            continue
        candidates = []
        for snippet in re.findall(r"`([^`\n]{3,2048})`", question.body):
            if "(" not in snippet:
                continue
            try:
                node = ast.parse(snippet.strip(), mode="eval").body
                if not isinstance(node, ast.Call):
                    continue
                target = call_notation.path(node.func)
                if target not in (step.target, step.target.rsplit(".", 1)[-1]):
                    continue
                # Only compare identical argument layouts. Positional vs
                # named arguments and omitted defaults require source review.
                call = call_notation.call(
                    node,
                    set(),
                    argument=lambda arg: call_notation.value(arg, references=False),
                )
                candidates.append(call)
            except (SyntaxError, ValueError, TypeError, RecursionError, OverflowError):
                continue
        if len(candidates) != 1:
            continue
        call = candidates[0]
        if (
            len(step.args) != len(call["args"])
            or step.kwargs.keys() != call["kwargs"].keys()
        ):
            continue
        pairs = [
            (f"第 {i} 个参数", x, y)
            for i, (x, y) in enumerate(zip(call["args"], step.args, strict=True), 1)
        ]
        pairs += [(k, v, step.kwargs[k]) for k, v in call["kwargs"].items()]
        for label, given, tested in pairs:
            if encode(given) != encode(tested):
                conflicts[f"q{number}"] = (
                    f"第 {number} 问 {step.target} 的{label}在题面为 {given!r}，"
                    f"用例为 {tested!r}。按考官已确认的输入同步题面、用例、答案与评分。"
                    "若更换用例请提交完整 examples 和本问材料。"
                )[:1200]
                break
    return conflicts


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
    if isinstance(case, PythonCase):
        return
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
        for case in [scenario(raw)]
        for row in _calls(case)
    ]
    for mark in question.get("marks", []):
        if _partial_credit_conflict(question, mark):
            return (
                f"参考答案允许逐项给输出分，评分项 {mark['key']} 却要求全部正确才给分。"
                "请核对已确认的评分要求，统一部分分条件与独立评分点。"
            )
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
                            f"{key} 输出 {idx} 对应调用的第 {i + 1} 个参数是上一步得到的 {inputs[i]!r}。"
                            "按实际赋值核对题面、参考答案、试考作答与判分依据。"
                        )
    return None


def _partial_credit_conflict(question, mark):
    # Compare only literal statements about the same ordered output list.
    # A condition for full marks is compatible with per-result partial credit.
    reference = question.get("reference") or ""
    anchor = mark["anchor"]
    if not re.search(
        r"(?:输出|结果)[^。；\n]{0,12}每正确一(?:行|项|个)[均即都可]{0,3}得分",
        reference,
    ):
        return False
    return bool(
        re.search(
            r"(?:输出|结果)[^。；\n]{1,200}全部(?:一致|正确|匹配)(?:才|方)(?:可|能)?得(?:该项|分)",
            anchor,
        )
        and not re.search(r"部分分|满分|全分|分档|否则|仍可|单独|不得分", anchor)
        and len(re.findall(r"\x60[^\x60\n]{1,80}\x60", anchor)) >= 2
        and sum(
            "输出" in item["anchor"] or "结果" in item["anchor"]
            for item in question["marks"]
        )
        == 1
    )


_EDGE = re.compile(
    r"\x60([A-Za-z0-9_]{2,80})\x60\s*的\s*(首|末|第一|最后一)(?:位|个字符|字母|个字母)\s*(?:是|为)?\s*\x60([A-Za-z0-9_])\x60"
)
_PATTERN = re.compile(
    r"第\s*(\d{1,5})\s*行(?:的)?(?:规则|正则(?:表达式)?)?\s*(?:是|为)?\s*\x60([^\x60\n]{5,180}\$)\x60"
)
_DIRECT = re.compile(
    r"\x60([A-Za-z][\w.]*)\(['\x22]([^\x22'\n\x60]{1,96})['\x22]\)\x60"
    r"\s*(?:由|在|经|先由|先在)\s*(第[^。；\n]{1,200})"
)
_MUTATION = re.compile(
    r"第\s*(\d{1,5})\s*行(?:把|将|在)([^，。、；\n]{1,56}?)(?:断开|拆开|分开|插入|替换为|替换成|改为|变成|改写为)"
)


_SUBSTITUTION = re.compile(
    r"\x60([^\x60\n]{5,150})\x60\s*[\u4e00-\u9fff]{0,6}替换[，,]?\s*"
    r"(?:把|将)\s*\x60([^\x60\n]{1,96})\x60\s*(?:变为|改为|替换为|变成)\s*\x60([^\x60\n]{1,96})\x60"
)


def _wrong_substitution(text, lines, traces):
    # Adjacent assignments to the same parameter. Never execute a pattern
    # from the repository or treat its order alone as evidence of a match.
    for pattern, before, after in _SUBSTITUTION.findall(text):
        matching = [row for row in traces if row.get("input") == before]
        if len(matching) != 1 or not matching[0].get("after_line"):
            continue
        row = matching[0]
        n, actual = row["after_line"][0]
        if actual != after or not 2 <= n <= len(lines):
            continue
        assignment = re.compile(
            rf"""^\s*{re.escape(row["parameter"])}\s*=\s*re\.sub\(\s*r(["'])([^"']+)\1\s*,"""
        )
        earlier = assignment.match(lines[n - 2])
        changed = assignment.match(lines[n - 1])
        if earlier and changed and pattern == earlier[2] and pattern != changed[2]:
            return (
                f"实测 {before!r} 在第 {n} 行才变成 {after!r}，说明引用的是第 {n - 1} 行的模式。"
                "请依据实际生效的赋值核对题面、答案、试答和评分。"
            )
    return None


_STRING_CALL = re.compile(
    r"""\x60([A-Za-z][\w.]*)\((['"])([^'"\x60\\]{1,96})\2\)\x60"""
)
_RULE_PAIR = re.compile(
    r"\x60([^\x60\n]{3,128})\x60\s*(?:→|->)\s*\x60([^\x60\n]{1,64})\x60"
)
_LITERAL_GROUP = re.compile(
    r"(?:\(\?i\))?\^?([A-Za-z0-9_-]*)\(([A-Za-z0-9_-]+)\)([A-Za-z0-9_-]*)\$?"
)


def _wrong_capture(text, traces):
    """A backreference to a different literal span changes the claimed rewrite.

    Compare a single explicit rule on a single call with its observed return.
    Neither the repository pattern nor the answer is compiled or evaluated.
    """
    pairs = _RULE_PAIR.findall(text)
    if len(pairs) != 1 or r"\1" not in pairs[0][1]:
        return None
    claimed = _LITERAL_GROUP.fullmatch(pairs[0][0])
    calls = _STRING_CALL.findall(text)
    if not claimed or len(calls) != 1:
        return None
    name, _, arg = calls[0]
    matches = [
        row
        for row in traces
        if row.get("single_input")
        and row["input"] == arg
        and name in (row["call"], row["call"].rsplit(".", 1)[-1])
    ]
    if len(matches) != 1:
        return None
    row = matches[0]
    for rule in row.get("substitutions", []):
        if (
            rule["line"] != row["return_line"]
            or not rule["changed"]
            or rule["replacement"] != pairs[0][1]
        ):
            continue
        measured = _LITERAL_GROUP.fullmatch(rule["pattern"])
        if (
            measured
            and "".join(measured.groups()) == "".join(claimed.groups())
            and measured[2] != claimed[2]
        ):
            return (
                f"{name} 对 {arg!r} 在第 {rule['line']} 行实际使用 "
                f"{rule['pattern']} → {rule['replacement']}，第一组是 {measured[2]!r}，"
                f"说明写成了 {claimed[2]!r}。请按实测核对，可直接用中文说明替换效果。"
            )
    return None


def _number(text):
    return (
        int(text) if text.isdigit() else "零一二三四五".index(text.replace("两", "二"))
    )


def _group_count(text, topic=""):
    # Explicit enumerations such as "两个团队 ...（团队 A）...（团队 B）".
    agreed = re.match(
        r"^\s*(?:给定|给出|对比|比较)([两二三四五2-5])(?:个|家|组|种|位)([\u4e00-\u9fff]{2,6}?)(?:的|[，、。\s])",
        topic,
    )
    if agreed and not re.search(r"至少|任选|例如|可选|另外|其他|之外|新增|不含", topic):
        group = agreed[2]
        # A list of sources can span multiple sentences. Do not count a
        # longer identifier such as "API" as a single-letter label.
        names = set(
            re.findall(rf"{re.escape(group)}[ \t]*([A-Z0-9])(?![a-zA-Z0-9_])", text)
        )
        expected = _number(agreed[1])
        if len(names) > expected:
            return (
                f"已确认的提纲指定 {expected} 个{group}，却标出 {'、'.join(sorted(names))}。"
                f"请把所有调用明确分配给 {expected} 个{group}，不要删除任何实测输入，"
                "也不要用模糊数量替代原约定。同一个来源可以对应多次调用。"
            )
    for sentence in re.split(r"[。\n；]", text):
        labels = {}
        for group, name in re.findall(
            r"[（(]([\u4e00-\u9fff]{2,6})\s*([A-Z0-9])[)）]", sentence
        ):
            labels.setdefault(group, set()).add(name)
        for group, names in labels.items():
            pattern = rf"([两二三四五2-5])(?:个|家|组|种|位){group}"
            claim = re.match(rf"^\s*{pattern}", sentence)
            if not claim or re.search(
                r"此外|另外|之外|至少|新增|增加|其他|还有|不含", sentence
            ):
                continue
            expected = _number(claim[1])
            if len(names) > expected:
                return f"同一句写了 {expected} 个{group}，却标出 {'、'.join(sorted(names))}。请统一实际归属。"
    return None


_NEIGHBOR = re.compile(
    r"\x60([a-zA-Z0-9_.-]{2,80})\x60[^，。；\x60\n]{0,16}"
    r"\x60([A-Za-z0-9])\x60\s*(前|后)(?:面|一位|一个字符|紧跟的字符)\s*"
    r"(不?是|为|并非)\s*(?:一个)?(大写字母|小写字母|数字)"
)


def _neighbor_conflict(text):
    for word, letter, side, claim, kind in _NEIGHBOR.findall(text):
        if word.count(letter) != 1:
            continue
        i = word.index(letter) + (-1 if side == "前" else 1)
        if not 0 <= i < len(word):
            continue
        value = word[i]
        ok = {
            "大写字母": value.isupper(),
            "小写字母": value.islower(),
            "数字": value.isdigit(),
        }
        if ok[kind] != (claim in ("是", "为")):
            return f"{word!r} 中 {letter!r} {side}一位是 {value!r}，与“{claim}{kind}”冲突。请核对真正的分支条件，删除无关推断。"
    return None


_SUFFIX_CLAIM = re.compile(
    r"\x60(\(\?i\))?([A-Za-z0-9_-]{1,48})\$\x60\s*"
    r"(?:也|仍|同样|可以|能够)?(?:会|能)?匹配(?:末尾的|字符串)?\s*\x60([A-Za-z0-9_.-]{1,96})\x60"
)
_PAIR_CLAIM = re.compile(
    r"\x60([a-zA-Z0-9])\x60\s*(?:后面是|紧接着|后紧跟|后一位是)\s*"
    r"(?:小写字母|大写字母|数字|字符)?\s*\x60([a-zA-Z0-9])\x60\s*[,，]\s*"
    r"(?:不符合|不匹配)\s*\x60\[(A-Z|a-z|0-9)\]\[(A-Z|a-z|0-9)\]\x60"
)


def literal_contradiction(text):
    """Check only unambiguous literal claims, including a reviewer's claim.

    The two lookups intentionally implement no general regex interpreter.
    """
    if re.search(
        r"误以为|误将|错误示例|反例|不得分|若写|如果|假设|并非|而非|是否|能否", text
    ):
        return None
    for fold, suffix, word in _SUFFIX_CLAIM.findall(text):
        if fold:
            suffix, word = suffix.lower(), word.lower()
        if not word.endswith(suffix):
            return f"{word!r} 不以 {suffix!r} 结尾，不能说该字面量结尾规则匹配。请核实真正生效的条件。"
    for a, b, first, second in _PAIR_CLAIM.findall(text):
        if first[0] <= a <= first[2] and second[0] <= b <= second[2]:
            return f"{a + b!r} 本身符合 [{first}][{second}]。请区分局部条件和整条规则，不猜测失败原因。"
    return None


def _text_conflict(text, lines, traces):
    for clause in re.split(r"[。；\n]", text):
        if re.search(
            r"误以为|误将|错误示例|反例|不得分|若写|如果|假设|并非|而非", clause
        ):
            continue
        issue = (
            _neighbor_conflict(clause)
            or literal_contradiction(clause)
            or _wrong_substitution(clause, lines, traces)
            or _wrong_capture(clause, traces)
            or _claim_conflict(clause, lines, traces)
        )
        if issue:
            return issue
    return None


def _claim_conflict(text, lines, traces):
    for call, claimed in _CLAIM.findall(
        re.sub(r"^(?:结论|答案|输出)[：:]\s*", "", text)
    ):
        # Check only direct string literals with a unique, single-input
        # invocation. Stored intermediate returns are not print positions.
        found = re.fullmatch(
            r"""([A-Za-z][\w.]*)\((['"])([^'"\x60\\]{1,96})\2\)""", call
        )
        if not found:
            continue
        matches = [
            row
            for row in traces
            if row.get("single_input")
            and "returned" in row
            and row["input"] == found[3]
            and found[1] in (row["call"], row["call"].rsplit(".", 1)[-1])
        ]
        if len(matches) == 1 and claimed != matches[0]["returned"]:
            return f"{call} 实际返回 {matches[0]['returned']!r}，说明写成了 {claimed!r}。请区分中间值与最终返回值。"
    for word, where, letter in _EDGE.findall(text):
        expected = word[0] if where in ("首", "第一") else word[-1]
        if expected != letter:
            return f"文字把 {word} 的{where}位写成 {letter}，实际为 {expected}。请核对字符位置及前后边界。"
    for number, pattern in _PATTERN.findall(text):
        n = int(number)
        if not 1 <= n <= len(lines) or "..." in pattern or "…" in pattern:
            continue
        line = lines[n - 1]
        if (
            "$" in line
            and pattern not in line
            and ("|" in pattern or "[" in pattern)
            and ("|" in line or "[" in line)
        ):
            return f"所引第 {n} 行的正则与固定源码原文不同。请核对实际匹配条件和结果，可用准确的中文说明并引用原文。"
    for name, arg, claim in _DIRECT.findall(text):
        matches = [
            row
            for row in traces
            if row["input"] == arg
            and name in (row["call"], row["call"].rsplit(".", 1)[-1])
        ]
        if len(matches) != 1:
            continue
        trace = matches[0]
        for line, description in _MUTATION.findall(claim):
            n = int(line)
            if (
                not 1 <= n <= len(lines)
                or n >= trace["return_line"]
                or re.search(r"未|不|无|没有|不会|假设|如果|若", description)
                or not re.match(
                    rf"\s*{re.escape(trace['parameter'])}\s*=(?!=)", lines[n - 1]
                )
            ):
                continue
            if n not in {step[0] for step in trace["after_line"]}:
                return f"{name} 对 {arg!r} 的额外执行没有记录到第 {n} 行改变参数。请根据实际变更逐项核对说明和试答，不能把未发生的变化写成已发生。"
    return None


def explanation_conflicts(document, files, traces, *, topics=()):
    """Narrow literal checks. Ambiguous sources/claims stay with the reviewer."""
    if document["kind"] != "repository_understanding":
        return {}
    paths = [p for p in files if p.endswith(".py") and not p.startswith("tests/")]
    lines = files[paths[0]].splitlines() if len(paths) == 1 else []
    problems = {}
    for i, question in enumerate(document["questions"], 1):
        topic = topics[i - 1] if i <= len(topics) else ""
        issues = []
        count_error = _group_count(question.get("body", ""), topic)
        if count_error:
            issues.append("题面 · " + count_error)
        rows = [
            t
            for check in question.get("checks", [])
            for t in traces.get(check["key"], [])
        ]
        fields = [
            ("reference", question.get("reference")),
            ("sample", question.get("sample")),
        ]
        fields.extend(("marks." + m["key"], m["anchor"]) for m in question["marks"])
        for field, text in fields:
            issue = _text_conflict(text or "", lines, rows)
            if issue:
                label = {"sample": "试考作答", "reference": "参考答案"}.get(
                    field, "评分点"
                )
                if not any(message.endswith(issue) for message in issues):
                    issues.append(label + " · " + issue)
        if issues:
            problems[f"q{i}"] = f"第 {i} 问" + " ".join(issues[:4])
    return problems
