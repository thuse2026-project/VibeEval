"""Apply small independent review fixes without regenerating unchanged checks."""

from copy import deepcopy

from app.authoring import examples, prompts
from app.authoring.corrections import Parts
from app.authoring.draft import Draft, Question
from app.exam_flow.types import digest


def applicable(data, feedback, checkpoint):
    return bool(
        data.get("document")
        and data["kind"] in ("repository_understanding", "code_review")
        and (feedback or {}).get("verdict") == "需核实"
        and (checkpoint.get("cycle") or 0) > 1
        and not checkpoint.get("revision_issues")
        and not checkpoint.get("questions")
    )


def request(data, feedback, question):
    current = deepcopy(data["document"])
    # The existing behavior is expressed as calls so the writer doesn't
    # mistake a serialized scenario for a request to recreate every step.
    draft = Draft.model_validate(current)
    for q, raw in zip(draft.questions, current["questions"], strict=True):
        raw["checks"] = [
            dict(operations=prompts.operations(c), expected=c.expected)
            for c in q.checks
        ]
    packet = prompts.context(data)
    packet.update(previous=current, feedback=feedback, rules=prompts.platform_facts())
    scope = (
        f"本次只修订第 {question} 问，只能交 q{question} 和该问需要新增的 sources。"
        if question
        else "允许的顶层键为 sources、first、fields 以及需要修改的 q1、q2 等实际题号。"
        "first 是第一阶段公开材料，只提示约定范围，不揭示考点和题目。fields 仅可改 C3、C5 和对应题型的非派生字段。"
    )
    if (data.get("decision") or {}).get("marks_only"):
        scope += "本次仅允许修订该问 marks、refs 及 reference 中的评分说明，不能改变试考作答、题面或用例。"
    return (
        prompts.header("主命题 Agent，按独立终审修订当前草稿")
        + prompts.read_manifest(data, previous=True)
        + """
逐项重新 read 核对 feedback。遵循已确认考点和题量。审核意见也可能出错，以实际源码和平台规则为准。
previous 是现稿。只交必要变更，不要重写整份题，未提交的字段及检查会原样保留。修好后平台将进行全量复验与独立复审。
"""
        + scope
        + """
例如只需补充评分依据时：{"sources":{"r_add":{"path":"file.py","start":20,"end":25}},"q2":{"refs":{"existing_mark_key":["s1","r_add"]}}}
sources 仅放新证据，编号以 r 开头，不能重复提交或覆盖已有 ID，每段最多80行。每个 refs 列表为对应评分点的完整引用，1 至 4 个编号，能覆盖核心实现即可。
qN 可单独交 refs（已有评分键到引用数组的映射），或交完整的 marks 数组（含 key、anchor、points、refs），二者只能选其一。
必要时在 qN 中替换 body、reference、sample（代码审阅用 findings）。小问标题未变时省略 title，修改标题时写在 qN 内部。不得在顶层写 title。分值仅写在 marks.points。正文和试考作答不要堆砌判分说明。
多问修订的结构为 {"q2":{"reference":"完整内容","sample":"完整内容"},"q3":{"reference":"完整内容"}}。正则或代码中的反斜杠一律转义为双反斜杠。只写有实际变动的字段。
已有检查由平台保留。除非输入或行为本身错误、无法体现已确认的考点，严禁额外添加用例或重写检查。
确需替换操作时，必须在该问同时提交完整的 body、reference、marks、sample 或 findings 和 examples 数组。
examples 每条是 {"name":"检查主题","lines":["cfg = {'count': 2}","module.get(cfg, 'count') == 2"]}，一次仅一个调用，使用真实模块，不要返回 checks。
输出单个变更 JSON 对象，禁止输出 questions 数组。C1、C2、C4 和仓库理解 U2、U3 由平台维护。
"""
        + prompts.json_text(packet)
    )


def change_question(data, files, number, old, patch):
    if not isinstance(patch, dict) or not patch or "checks" in patch:
        raise ValueError("只给本问变更字段，沿用 checks 或用 examples 变更操作")
    if "refs" in patch:
        refs = patch.pop("refs")
        if (
            "marks" in patch
            or not isinstance(refs, dict)
            or not refs
            or not set(refs) <= {mark["key"] for mark in old["marks"]}
        ):
            raise ValueError(
                "refs 应为本问已有评分键到引用编号数组的映射，不要同时提交 marks"
            )
        patch["marks"] = [
            {**mark, "refs": refs.get(mark["key"], mark["refs"])}
            for mark in old["marks"]
        ]
    if "examples" in patch:
        answer = "findings" if data["kind"] == "code_review" else "sample"
        if not {"body", "reference", "marks", answer} <= patch.keys():
            raise ValueError("更改操作时请同时提交本问题干、结论、评分与试考作答")
        patch["checks"] = [
            c.model_dump(mode="json")
            for c in examples.cases(data, files, number, patch.pop("examples"))
        ]
    return Question.model_validate({**old, **patch}).model_dump(mode="json")


def apply(data, files, row, question):
    before = data["document"]
    doc = deepcopy(before)
    changes = deepcopy(row)
    extra = changes.pop("sources", {})
    if (
        not isinstance(extra, dict)
        or set(extra) & doc["sources"].keys()
        or any(not k.startswith("r") for k in extra)
    ):
        raise ValueError("仅以新的 r 前缀编号补充证据")
    for key, ref in extra.items():
        doc["sources"][key] = (
            prompts.Quote.model_validate(ref).locate(files).model_dump()
        )
    if not question:
        if "first" in changes:
            doc["first"] = changes.pop("first")
        fields = changes.pop("fields", {})
        writable = set(doc["fields"]) - {"C1", "C2", "C4", "U2", "U3"}
        if not isinstance(fields, dict) or not set(fields) <= writable:
            raise ValueError("fields 仅可提交 " + "、".join(sorted(writable)))
        doc["fields"].update(fields)
    allowed = [question] if question else range(1, len(doc["questions"]) + 1)
    if set(changes) - {f"q{n}" for n in allowed}:
        raise ValueError(
            "只提交允许范围内的变更。使用 q 加题号，不提交整题或 questions 数组"
        )
    errors = {}
    for key, patch in changes.items():
        n = int(key[1:])
        try:
            old = doc["questions"][n - 1]
            doc["questions"][n - 1] = change_question(data, files, n, old, patch)
        except (TypeError, KeyError, ValueError, AttributeError) as exc:
            errors[key] = prompts.contract_error(exc)
    if errors:
        raise Parts(errors, {k: (k,) for k in errors})
    draft = Draft.model_validate(doc)
    used = {r for q in draft.questions for m in q.marks for r in m.refs}
    used.update(r for f in draft.fields.values() for r in f.refs)
    if set(extra) - used:
        raise ValueError("新增源码范围必须用于本次修订的源码依据")
    result = prompts.finish(data, files, draft, data["variants"])
    if digest(before) == digest(result[0]):
        raise ValueError("没有变更，请按核实后的实际问题修订")
    return result
