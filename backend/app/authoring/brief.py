"""Bind examiner-authored directions to stable question numbers.

These are verbatim instructions, not a second generated summary. Numbered
assignments are authored by the examiner. Only the remaining slots need an
agent proposal. Unscoped prose stays in the conversation for independent review.
"""

import ast
import re

from app.authoring import constraints, native

POLICY = (
    "question_requirements 按实际题号绑定考官原话。topic 为指定考点，updates 按时间追加，"
    "后说的明确变更覆盖旧条件，没改的数量、输入、排除项和业务场景仍有效。"
    "各问独立满足，不能换序、靠其他问代替或另加排除的对照。"
    "对相近行为选能区分它们的输入，按真实语义选接口，不凭名称猜测。"
)

_NUMBER = re.compile(
    r"第\s*([一二三四五1-5])\s*(?:小问|问|小题)|(?<![a-zA-Z0-9_])[qQ]([1-5])(?![a-zA-Z0-9_])"
)
_TOPIC = re.compile(
    r"^(?:请|希望|我想|要|需要|必须|应该|主要|重点|仅|只|专门|就|仍然|改为|改成|继续|用来|还是|来)*"
    r"(?:考查|考察|考核|考(?!生|官|试)|围绕|聚焦|关注|测试|验证|分析|使用|调用|用(?!例)|要求(?!实测|评分|分值|验证)|让考生|设计为|设置为|安排|负责|关于|主题是|的考点是)"
)
_REPLACE = re.compile(
    r"^(?:的?(?:主题|考点|内容|方向|考查内容))?(?:请|要|希望|直接|只|重新|全部|整体)*(?:改为|改成|换成|换为|替换为|变为|改考|改用|改成考查)"
)
_CANCEL = re.compile(
    r"^(?:的?(?:主题|考点|要求|限制))?(?:(?:不再指定|不做限制|取消限定|不限)(?=$|[,，]|考点|主题|方向)|由你(?:来|自行|自己)?设计|自由发挥)"
)
_DOUBT = re.compile(
    r"^(?:如果|假如|例如|比如|能否|可否|是否|为什么|讨论|假设|可以考虑|建议)"
)
_GROUP = re.compile(
    r"第\s*[一二三四五1-5]\s*(?:小问|问|小题)?\s*(?:和|及|与|到|至|或|、|~|-)\s*(?:第\s*)?[一二三四五1-5]|[qQ][1-5]\s*(?:和|及|与|到|至|或|、|~|-)\s*[qQ][1-5]"
)
_GLOBAL = re.compile(
    r"[,，]\s*(?=(?:其[余他]|剩下|全部|所有|每一?|五|5)(?:[一二三四五1-5个道小]*)问|其余|其他|剩下|整题|其他要求)"
)
_PREFIX = re.compile(
    r"(?:^|[，,、：:])\s*(?:请|我的要求是|希望|我希望|我想|想让|让|把|将|只|仅|调整|修改|更改|针对|对于|关于|其中|另外|再|还有|然后|在|给|单独|重新|至于|重点|以及|和|并且|并)*\s*$"
)


def count(kind):
    return {"repository_understanding": 5, "code_review": 1}.get(kind, 2)


def clauses(text):
    """Do not turn a comparison, a question or an example into an assignment."""
    for sentence in re.findall(r"[^。；;！!？?\n]+[？?]?", text):
        sentence = sentence.strip()
        if (
            sentence.endswith(("?", "？"))
            or _DOUBT.match(sentence)
            or _GROUP.search(sentence)
        ):
            continue
        matches = list(_NUMBER.finditer(sentence))
        for i, marker in enumerate(matches):
            prefix = sentence[: marker.start()]
            if not _PREFIX.search(prefix) and not (
                i and prefix.endswith(("并", "和", "以及"))
            ):
                continue
            end = matches[i + 1].start() if i + 1 < len(matches) else len(sentence)
            span = _GLOBAL.split(sentence[marker.start() : end], maxsplit=1)[0].rstrip(
                " ,，、"
            )
            rest = span[len(marker[0]) :].strip()
            body = rest.lstrip(" ：:，,、-")
            if not body or _DOUBT.match(body):
                continue
            number = marker[1] or marker[2]
            key = "q" + (
                number if number.isdigit() else str("一二三四五".index(number) + 1)
            )
            if _CANCEL.match(body):
                yield key, "cancel", span
            elif _REPLACE.match(body):
                yield key, "replace", span
            elif _TOPIC.match(body) or rest.startswith((":", "：")):
                yield key, "topic", span
            else:
                # Preserve a numbered clarification without treating an
                # arbitrary verb as permission to replace the whole topic.
                yield key, "note", span


def collect(data):
    result = {}
    for row in constraints.directions(data):
        text = row["text"]
        if replaces_topics(text):
            result.clear()
        number = row.get("question") or constraints.discussion_target(text)
        scope = f"q{number}" if number else None
        if (
            not scope
            and not text.endswith(("?", "？"))
            and re.search(
                r"(?:^|[。；;，,\n])\s*(?:请)?(?:取消|清除|放弃)(?:之前|此前|原来|原有)?(?:的)?(?:所有|全部|各问)(?:指定)?(?:考点|题号要求|小问要求)",
                text,
            )
        ):
            result.clear()
        scoped = False
        for key, action, span in clauses(text):
            if scope and key != scope:
                continue
            if data.get("kind") in (
                "feature_extension",
                "bug_fix",
                "code_review",
            ) and int(key[1:]) > count(data["kind"]):
                # A reference to a finding or step isn't a numbered answer.
                continue
            if action in ("cancel", "replace"):
                result.pop(key, None)
            scoped = True
            if action == "cancel":
                continue
            item = result.setdefault(key, {})
            if action in ("topic", "replace") and "topic" not in item:
                item["topic"] = span
            elif span != item.get("topic") and span not in item.get("updates", ()):
                item.setdefault("updates", []).append(span)
        if (
            scope
            and (
                not scoped
                or row.get("question")
                and scope in result
                and len(re.findall(r"[^。！？\n]+", text)) > 1
            )
            and not text.endswith(("?", "？"))
            and not _DOUBT.match(text)
        ):
            item = result.setdefault(scope, {})
            if text not in item.get("updates", ()):
                item.setdefault("updates", []).append(text)
    return result


def replaces_topics(text):
    return bool(
        not text.endswith(("?", "？"))
        and re.search(
            r"(?:重新设计|全部替换|替换|重做|换掉|重写|推翻)(?:之前的?|原先的?|原有的?|原|全部|所有|整套|整道)*(?:[5五]个?小?问|全部小?问|所有小?问|整题|整套考点)",
            text,
        )
    )


def plan_change(data):
    """Return a selected slot, zero for a single delegated slot, or None.

    Only constrain an explicit request to preserve the remaining proposal.
    Plain discussion and intentionally global changes never pin new slots.
    """
    previous = data.get("previous_plan") or {}
    if (
        len(previous.get("outline", [])) != 5
        or previous.get("kind") != "repository_understanding"
    ):
        return None
    row = (data.get("conversation") or [{}])[-1]
    text = row.get("text", "").strip()
    if (
        row.get("role") != "examiner"
        or text.endswith(("？", "?"))
        or replaces_topics(text)
        or _GROUP.search(text)
    ):
        return None
    target = constraints.discussion_target(text)
    if target:
        return target
    keep = re.search(
        r"(?:其他|其它|其余|剩下)[^。；\n]{0,25}(?:不变|不动|保持|保留|照旧|别改|不改)",
        text,
    )
    if not keep:
        return None
    numbers = {m[1] or m[2] for m in _NUMBER.finditer(text)}
    if len(numbers) == 1:
        raw = next(iter(numbers))
        return int(raw) if raw.isdigit() else "一二三四五".index(raw) + 1
    if not numbers and re.search(
        r"(?:其中一(?:道|个|问)|[一1]个小问|只改一|仅改一)", text
    ):
        return 0
    return None


def preserve(data, details, target):
    previous = data["previous_plan"]
    for k in ("audience", "difficulty"):
        if previous.get(k):
            details[k] = previous[k]
    for number, old in enumerate(previous["outline"], 1):
        if number == target:
            continue
        details["outline"][number - 1] = old
        key = str(number)
        if key in previous.get("static", {}):
            details["static"][key] = previous["static"][key]
        else:
            details["static"].pop(key, None)
    if details.get("check_questions") or previous.get("check_questions"):
        details["check_questions"] = [
            i
            for i in range(1, len(previous["outline"]) + 1)
            if str(i) not in details["static"]
        ]
    details["changed_question"] = target


def fixed(directions):
    """Keep a confirmed slot intact even if the surrounding plan is regenerated."""
    result = {}
    for key, row in directions.items():
        if "topic" not in row:
            continue
        text = "。".join([row["topic"], *row.get("updates", ())])
        # The brief and original messages carry the complete wording even
        # when a long conversation no longer fits a single outline field.
        if len(text) > 1600:
            text = row["topic"][:1500] + "…（完整要求见考官对话，以后续修改为准）"
        result[key] = text
    return result


def free_keys(fixed_topics, size):
    return [f"q{i}" for i in range(1, size + 1) if f"q{i}" not in fixed_topics]


def assemble(outline, topics, size):
    """An unlabeled full list must not silently shift user-assigned topics."""
    keys = free_keys({}, size)
    if set(topics) - set(keys):
        raise ValueError("题型须能容纳考官指定的全部题号")
    free = free_keys(topics, size)
    if not free and outline is None:
        outline = {}
    if isinstance(outline, list) and len(outline) == len(free):
        # Only the free questions may be ordered by the author.
        outline = dict(zip(free, outline, strict=True))
    if isinstance(outline, list) and len(outline) == size:
        outline = dict(zip(keys, outline, strict=True))
    if isinstance(outline, dict):
        if all(re.fullmatch("[1-5]", k) for k in outline):
            outline = {"q" + k: v for k, v in outline.items()}
        if set(outline) == set(keys) and all(
            outline[k] in (None, "", v) for k, v in topics.items()
        ):
            outline = {k: outline[k] for k in free}
        if set(outline) == set(free) and all(
            isinstance(v, str) and v.strip() for v in outline.values()
        ):
            merged = {**outline, **topics}
            for key, text in outline.items():
                if match := _NUMBER.match(text.strip()):
                    number = match[1] or match[2]
                    index = (
                        int(number)
                        if number.isdigit()
                        else "一二三四五".index(number) + 1
                    )
                    if key != f"q{index}":
                        raise ValueError(
                            f"{key} 的文字引用了不同题号，请按指定编号返回考点"
                        )
            if any(v.strip() in topics.values() for v in outline.values()):
                raise ValueError("不得把考官固定的考点重复安排到其他题号")
            return [merged[k] for k in keys]
    raise ValueError(
        "平台已固定 "
        + "、".join(sorted(topics))
        + "。outline 仅返回对象，键恰好为 "
        + ("、".join(free) or "空（{}）")
        + "，值为各问字符串。不重排指定考点。"
    )


def unbound(data):
    """Pre-upgrade suggestions remain visible, never silently change their ID."""
    plan = data.get("proposal") or {}
    return bool(
        plan.get("outline")
        and not plan.get("fixed_questions")
        and not data.get("decision")
        and not data.get("document")
        and fixed(collect(data))
    )


def check_calls(data, files, number, cases):
    """Only check a direct, explicitly mandated public Python entry point."""
    row = data.get("question_requirements", {}).get(f"q{number}")
    if not row or not files or not cases:
        return
    mandated = None
    for text in [row.get("topic", ""), *row.get("updates", ())]:
        if constraints.marks_only(text):
            continue
        if re.search(
            r"无需|不用|不必|不再|取消|不要|允许|可以|任选|或者|或是|禁止|例如|比如",
            text,
        ):
            if re.search("调用|使用|接口|函数", text):
                mandated = None
            continue
        names = re.findall(
            r"(?:必须|务必|要求|只|仅|直接|改为|改成)\s*(?:直接)?(?:调用|使用)\s*[\x60]?([A-Za-z]\w*)\b",
            text,
            flags=re.ASCII,
        )
        if names:
            mandated = names[0] if len(set(names)) == 1 else None
    if not mandated:
        return
    entries = [
        path[:-3].replace("/", ".").removesuffix(".__init__") + "." + mandated
        for path, source in files.items()
        if path.endswith(".py")
        and not path.startswith("tests/")
        and re.search(r"^def " + re.escape(mandated) + r"\s*\(", source, re.M)
    ]
    if len(entries) != 1:
        return
    used = set()
    for case in cases:
        if isinstance(case, native.PythonProbe):
            tree, imports, _ = case.syntax(files)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    root, sep, tail = ast.unparse(node.func).partition(".")
                    if root in imports:
                        used.add(imports[root] + sep + tail)
        else:
            used.update(step.target for step in case.steps)
    if entries[0] not in used:
        raise ValueError(
            f"第 {number} 问须按考官原话直接调用 {entries[0]}，其他小问或仅导入不能替代本问的实测"
        )
