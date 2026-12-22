"""Conservative, objective checks on explicit scoped examiner instructions.

These checks only cover facts with an unambiguous representation. They never
supply missing values or replace independent review of the text and intent.
"""

import ast
import re

_DIGITS = "零一二三四五六七八九十"
_QUESTION = r"(?:第\s*([一二三四五1-5])\s*(?:小问|问|小题)|[qQ]([1-5])(?![0-9]))"
_LIMIT = r"(?<![不非])(?:只|仅|单独)\s*(?:需要|需|想|希望)?\s*(?:修改|更新|调整|替换|重写|更换|改动|改写|换掉|改|调)?\s*"
_MARKS = r"(?:的)?(?:评分(?:标准|规则|细则|点)?|判分(?:标准|规则|细则)?|给分(?:标准|点)?|分值|分配比例|分数)"

_EVERY = r"(?:逐问|每一?小?问|(?<![第0-9])[五5]小?问|全部小?问|所有小?问)"
_RUN = r"(?:实测|实际(?:执行|运行)|跑一遍|可执行(?:验证)?用例)"
_COVERAGE = re.compile(_EVERY + r"[^，,。；;！？\n]{0,24}?" + _RUN)


def all_checks_requested(*messages):
    """Recognize only explicit universal requests, not questions or options.

    A later static exception leaves coverage to the updated proposal. Do not
    remove checks already bound to an approved revision.
    """
    required = False
    for message in messages:
        for phrase in re.findall(r"[^，,。；;！？?\n]+[？?]?", message):
            if phrase.endswith(("?", "？")):
                continue
            if "静态" in phrase and not re.search("不允许|不能|不要|不用", phrase):
                required = False
            if _COVERAGE.search(phrase) and not re.search(r"第\s*[5五]小?问", phrase):
                required = not re.search(
                    r"不|无须|无需|可选|是否|能否|如果|或|建议|尽量", phrase
                )
    return required


def scoped_target(message):
    """Narrow only an explicit, single-question instruction."""
    numbers = set()
    for pattern in (_LIMIT + _QUESTION, _QUESTION + r"\s*" + _LIMIT + _MARKS):
        for match in re.finditer(pattern, message):
            if re.match(
                r"\s*(?:和|及|与|到|至|或|、|，|,|~|-)\s*(?:第\s*)?(?:[一二三四五1-5]\s*(?:小题|小问|问)|[qQ][1-5])",
                message[match.end() :],
            ):
                return None
            number = match[1] or match[2]
            numbers.add(int(number) if number.isdigit() else _DIGITS.index(number))
    return next(iter(numbers)) if len(numbers) == 1 else None


def discussion_target(message):
    """Project evidence only for explicitly narrowed, unambiguous requests."""
    target = scoped_target(message)
    if not target:
        return None
    for m in re.finditer(_QUESTION, message):
        raw = m[1] or m[2]
        if target != (int(raw) if raw.isdigit() else _DIGITS.index(raw)):
            return None
    return target


def rubric_target(message):
    """Identify an unambiguous rubric lookup. Never use it to authorize an edit."""
    if not re.search(_MARKS + r"|[扣得满减加]分|多少分|几分|打分", message):
        return None
    if re.search(
        _EVERY + r"|整题|全题|各问|[其别][他余的]|其余|对比|比较|相较"
        r"|第\s*[一二三四五1-5]\s*(?:和|及|与|到|至|或|、|，|,|~|-)\s*(?:第\s*)?[一二三四五1-5]"
        r"|(?:问|小题|[qQ][1-5])\s*(?:和|及|与|到|至|或|、|，|,|~|-)\s*[一二三四五1-5]\s*(?:小题|小问|问)",
        message,
    ):
        return None
    numbers = set()
    for match in re.finditer(_QUESTION, message):
        raw = match[1] or match[2]
        numbers.add(int(raw) if raw.isdigit() else _DIGITS.index(raw))
    return next(iter(numbers)) if len(numbers) == 1 else None


def marks_only(message):
    """A grading-only request must not cause an example redesign."""
    return weights_only(message) or bool(
        re.search(_LIMIT + "(?:" + _QUESTION + r"\s*)?" + _MARKS, message)
    )


def weights_only(message):
    """An explicit allocation-only edit freezes all grading conditions."""
    weight = r"(?:的)?(?:评分点的?)?(?:分值|分数分配|分配比例|权重)(?!与|和|及|、)"
    return bool(
        re.search(_LIMIT + "(?:" + _QUESTION + r"\s*)?" + weight, message)
        or re.search(_QUESTION + r"\s*" + _LIMIT + weight, message)
    )


def amendment_basis(data):
    """Latest whole-plan edit for this proposal, scoped per original question.

    An old outline resolves references. It cannot override a later instruction.
    A replacement proposal has a different ID, even in the same conversation.
    """
    proposal_id = (data.get("proposal") or {}).get("id")
    if not proposal_id:
        return {}
    for row in reversed(data.get("conversation", [])):
        if (
            row.get("role") == "examiner"
            and not row.get("acknowledgement")
            and row.get("proposal_id") == proposal_id
            and row.get("previous_topics")
        ):
            return {
                f"q{n}": dict(before=topic, change=row["text"])
                for n, topic in enumerate(row["previous_topics"], 1)
            }
    return {}


def directions(data):
    """The examiner is authoritative. Do not turn model summaries into constraints."""
    rows = []
    if data.get("goal"):
        rows.append({"text": data["goal"]})
    for entry in data.get("conversation", []):
        if entry.get("role") != "examiner" or entry.get("acknowledgement"):
            continue
        row = {"text": entry["text"]}
        if entry.get("question"):
            row["question"] = entry["question"]
        rows.append(row)
    decision = data.get("decision") or {}
    if decision.get("amend") and decision.get("text"):
        # Older records have no scope on the conversation entry.
        if not rows or rows[-1]["text"] != decision["text"]:
            rows.append({"text": decision["text"]})
        if decision.get("question"):
            rows[-1]["question"] = decision["question"]
    return rows


_CEILING = re.compile(
    r"(?:每(?:一|个|道)?小?问|" + _QUESTION + r")\s*(?:都|各)?\s*"
    r"(?:最多|至多|不超过|不多于)\s*([1-9]|[一二两三四五六七八九十])\s*"
    r"(?:种|个|条)\s*(?:不同的?)?(?:输入(?:值|字符串)?|写法|字符串)(?=$|[，。；,;！!\n\s])"
)


def input_limits(data):
    """Caps on distinct literal inputs, not on observations, arguments or list sizes."""
    if data.get("kind") != "repository_understanding":
        return {}
    limits = {}
    for row in directions(data):
        scope = [row["question"]] if row.get("question") else range(1, 6)
        for sentence in re.findall(r"[^。！？!?\n]+[。！？!?]?", row["text"]):
            if sentence.endswith(("?", "？")) or re.search(
                r"建议|能否|是否|如果|例如|可选|尽量|假设|以前|原先|之前", sentence
            ):
                continue
            if re.search(
                r"不限|不再限制|取消.{0,8}限制|放宽|改为|改成|除外|例外", sentence
            ):
                # Never enforce a stale count after an ambiguous replacement.
                if re.search(r"输入|写法|字符串|数量|限制|除外|例外", sentence):
                    for n in scope:
                        limits.pop(n, None)
                if re.search(r"除外|例外", sentence):
                    continue
            for match in _CEILING.finditer(sentence):
                raw = match[1] or match[2]
                count = match[3].replace("两", "二")
                maximum = int(count) if count.isdigit() else _DIGITS.index(count)
                for n in scope:
                    if not raw or raw in (str(n), _DIGITS[n]):
                        limits[n] = maximum
    return limits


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
    row = data.get("question_requirements", {}).get(f"q{n}", {})
    rules = {}
    for instruction in [row.get("topic", ""), *row.get("updates", ())]:
        if re.search(r"不再限制|不限|取消.{0,6}限制|放宽", instruction):
            rules.pop("input_list_length", None)
        sizes = lengths(instruction)
        if len(sizes) == 1:
            rules["input_list_length"] = next(iter(sizes))
    if decision.get("question") != n or not decision.get("amend"):
        return rules
    text = decision.get("text", "")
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
    check_input_limit(number, cases, input_limits(data).get(number))


def _method_inputs(code, names):
    """Match direct, named calls, not tokens in comments or inert branches."""
    result = {name: set() for name in names}
    assigned = {}
    for statement in ast.parse(code).body:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
            if isinstance(target, ast.Name):
                assigned[target.id] = statement.value
        if not isinstance(statement, (ast.Expr, ast.Assign)):
            continue
        for call in ast.walk(statement.value):
            if not (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr in result
                and call.args
            ):
                continue
            first = call.args[0]
            if isinstance(first, ast.Name):
                first = assigned.get(first.id, first)
            result[call.func.attr].add(ast.dump(first))
    return result


def preserved_comparison(approved, number, checks):
    """An additive edit must retain a requested, already demonstrated comparison.

    Apply only to an explicit pair of methods that used a common argument
    before the edit. A different input or an entirely new scenario remains
    an examiner choice. Complex programs are left to independent review.
    """
    if not approved or not approved.get("document"):
        return
    decision = approved.get("decision") or {}
    text = decision.get("text", "")
    if decision.get("question") != number or not re.search(r"保留|保持|沿用", text):
        return
    old = approved["document"]["questions"][number - 1]["checks"]
    if not (
        len(old) == len(checks) == 1
        and old[0].get("python")
        and checks[0].get("python")
    ):
        return
    for clause in re.split(r"[，,。；;\n]", text):
        if not re.search(r"比较|对照|对比|差异|区别", clause) or re.search(
            r"取消|不再|无需|不要|分别改为", clause
        ):
            continue
        names = set(re.findall(r"[A-Za-z][A-Za-z_0-9]*", clause))
        if len(names) != 2:
            continue
        before = _method_inputs(old[0]["python"], names)
        if not set.intersection(*before.values()):
            continue
        after = _method_inputs(checks[0]["python"], names)
        if set.intersection(*after.values()):
            continue
        if re.search(r"\b(?:for|while|def)\b", checks[0]["python"]) and any(
            not calls for calls in after.values()
        ):
            continue
        pair = "、".join(sorted(names))
        return f"考官明确保留 {pair} 的同输入比较。原程序中两种调用使用同一输入，新程序没有这一组对照。先保留原来的两组操作并分别读取结果，再用独立对象完成新增场景，不能只在后续辅助步骤调用其中一种方法。"


def comparison_conflicts(approved, document):
    n = ((approved or {}).get("decision") or {}).get("question")
    if (
        n
        and document
        and (
            message := preserved_comparison(
                approved, n, document["questions"][n - 1]["checks"]
            )
        )
    ):
        return {f"q{n}": message}
    return {}


def check_input_limit(number, cases, maximum):
    if maximum is None:
        return
    # A single scalar supplied to the same repository function is directly
    # countable. Derived observations, multiple parameters and compound
    # operations have no such mapping and remain under semantic review.
    observed = {}
    for case in cases:
        for step in case.steps:
            if "." not in step.target or step.target.startswith("$"):
                continue
            if len(step.args) != 1 or type(step.args[0]) not in (str, int, float, bool):
                continue
            value = step.args[0]
            inputs = observed.setdefault(step.target, set())
            inputs.add((type(value), value))
            if len(inputs) > maximum:
                raise ValueError(
                    f"第 {number} 问考官限定至多 {maximum} 种输入，"
                    f"同一接口已有 {len(inputs)} 个不同的输入值。"
                    "只保留考官指定的情形，去掉额外对照。不要删除相同输入的必要观测。"
                )


def input_conflicts(doc, limits):
    errors = {}
    for number, q in enumerate(doc.questions, 1):
        try:
            check_input_limit(number, q.checks, limits.get(number))
        except ValueError as error:
            errors[f"q{number}"] = str(error)
    return errors


def check_scalar_count(number, topic, cases):
    """Check the minimum observation count for separately specified scalar inputs.

    Limit this to initial, explicit lists of scalar inputs. Structured data,
    intermediate results, batch strings and alternatives need human or model review.
    """
    match = re.match(
        r"^\s*(?:给定|给出|分别传入|对比|分别处理)\s*([两二三四五2-5])\s*(?:个|组|条)"
        r"(?:[\u4e00-\u9fff]{1,6}的)?(?:[\u4e00-\u9fff]{0,6}名(?:称)?|字符串|文本|输入值)(?=[，、。,\s])",
        topic,
    )
    if not match or re.search(
        r"任选|选择|或|例如|可选|仅|其中一|同一|相同|一起|批量|拼接|合并|分隔|拆分|解析",
        topic,
    ):
        return
    steps = [step for case in cases for step in case.steps]
    if not steps or not all(
        "." in step.target
        and not step.target.startswith("$")
        and not step.store
        and not step.kwargs
        and len(step.args) == 1
        and type(step.args[0]) is str
        and re.fullmatch(r"[\w.-]{1,96}", step.args[0])
        for step in steps
    ):
        return
    n = match[1].replace("两", "二")
    required = int(n) if n.isdigit() else _DIGITS.index(n)
    if len(steps) < required:
        raise ValueError(
            f"第 {number} 问提纲指定了 {required} 个输入，但只有 {len(steps)} 个单参数观测。"
            "请为每个指定输入分别提交观测。两个输入的输出相同也需要分别验证。"
        )


def check_entry(number, topic, files, cases):
    """Only enforce a single named module function in a behavior question.

    Alternatives, internal calls and implementation details need a reviewer.
    Match module definitions, never import or run the repository here.
    """
    if not re.search(r"行为|结果|返回|输出|执行|运行|实测|调用", topic) or re.search(
        r"不|无需|无须|避免|排除|或|可选|例如|间接|内部|实现|通过其他|任选", topic
    ):
        return
    names = set(
        re.findall(r"(?<![\w])([a-zA-Z][a-zA-Z0-9_]+)(?![\w])", topic, re.ASCII)
    )
    if not names:
        return
    targets = set()
    for path, text in files.items():
        if not path.endswith(".py") or path.startswith("tests/"):
            continue
        mod = path[:-3].replace("/", ".").removesuffix(".__init__")
        for name in re.findall(r"^def ([A-Za-z]\w*)\s*\(", text, re.M):
            if name in names:
                targets.add(f"{mod}.{name}")
    if len(targets) == 1 and not any(
        step.target in targets for case in cases for step in case.steps
    ):
        raise ValueError(
            f"第 {number} 问只改变验证方式。请保留原提纲的输入场景，直接调用 {next(iter(targets))} 核对行为。"
        )


def check_document(data, doc):
    limits = input_limits(data)
    for number, question in enumerate(doc.questions, 1):
        rule = for_question(data, number)
        if "input_list_length" in rule or number in limits:
            check_examples(data, number, question.checks)
        if "input_list_length" in rule:
            require_size(
                number, rule["input_list_length"], code_sizes(question.body), "题面示例"
            )
        points = rule.get("mark_points")
        if points and sorted(m.points for m in question.marks) != points:
            raise ValueError(
                f"第 {number} 问须按考官原话分配评分点，分值为 {points}，请核对各项含义"
            )
