"""One independent, source-backed editorial review of a measured text draft."""

import ast
from typing import Literal

from pydantic import Field

from app.authoring import catalog, constraints, facts, prompts, sources
from app.authoring.agent import require_tools
from app.authoring.draft import Strict
from app.authoring.opencode import MODEL, RunError
from app.exam_flow.types import digest

PROTOCOL = "source-review-2"


def enabled(data):
    # Legacy plans can lack a confirmed per-question outline. They still
    # need the clarification stage and must retain their original protocol.
    if not (data.get("proposal") or {}).get("outline"):
        return False
    return data.get("kind") in {"repository_understanding", "code_review"} and data.get(
        "review_policy"
    ) in {"material-v1", PROTOCOL}


def preflight(data, files):
    plan = prompts.active_plan(data)
    if (
        data["decision"]["id"] != data["proposal"]["id"]
        or plan["kind"] != data["kind"]
        or not plan["outline"]
        or not plan["sources"]
        or any(ref["path"] not in files for ref in plan["sources"].values())
        or not prompts.required_checks(data) <= set(range(1, len(plan["outline"]) + 1))
    ):
        raise RunError("REVIEW_REQUIRED")
    return dict(
        verdict="通过",
        method="platform",
        conclusion="已核对确认版本、题型、提纲和授权源码范围。",
        issues=[],
        refs=[],
        fields=[],
    )


class Finding(Strict):
    question: int = Field(ge=1, le=5)
    severity: Literal["major", "risk", "suggestion", "decision"]
    category: Literal["fact", "scope", "grading", "answerability", "leak", "coverage"]
    description: str = Field(min_length=2)
    evidence: str = Field(min_length=2)
    suggestion: str = Field(min_length=2)


class Review(Strict):
    verdict: Literal["通过", "需核实", "需考官决定"]
    checked: list[int]
    issues: list[Finding]
    probe: dict | None = None


def inputs(data, doc, behavior):
    numbered = facts.numbered(doc)
    grid = facts.facts(doc, behavior, dict.fromkeys(numbered))
    questions = {}
    for key, q in numbered.items():
        sheet = grid["questions"][key]
        questions[key] = dict(
            title=q.title,
            body=q.body,
            reference=q.reference,
            sample=q.sample or [f.model_dump() for f in q.findings],
            marks=sheet["marks"],
            calls=sheet["calls"],
            observations=sheet["observations"],
        )
    return dict(
        title=doc.title,
        kind=doc.kind,
        first=doc.first,
        phases=prompts.timing(doc.kind),
        goal=data["goal"],
        directions=constraints.directions(data),
        examiner=prompts.requirements(data),
        outline=prompts.confirmed_topics(data),
        decision=data["decision"].get("text"),
        fields=doc.model_dump(mode="json")["fields"],
        sources={k: v.model_dump() for k, v in doc.sources.items()},
        questions=questions,
        responses=data.get("author_receipt", {}).get("review_responses"),
    )


def execution_index(files, behavior, *, canonical=False):
    """Name repository function bodies reached at each statement, never infer missing calls."""
    ranges = {}
    result = {}
    for case in behavior.get("results", {}).get("checks", []):
        if not case.get("visits"):
            continue
        steps = {}
        for row in case["visits"]:
            reached = []
            paths = row["lines"]
            # JSONB object order is not a trace of execution. Keep in-file
            # line order, canonicalize paths only in the new protocol.
            for path in sorted(paths) if canonical else paths:
                lines = paths[path]
                if path not in ranges:
                    try:
                        tree = ast.parse(files[path])
                    except (SyntaxError, RecursionError, ValueError):
                        ranges[path] = []
                    else:
                        ranges[path] = sorted(
                            (
                                node.end_lineno - node.lineno,
                                node.lineno,
                                node.end_lineno,
                                node.name,
                            )
                            for node in ast.walk(tree)
                            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        )
                for line in lines:
                    for _, start, end, name in ranges[path]:
                        if start <= line <= end:
                            label = f"{path}:{start} {name}"
                            if label not in reached:
                                reached.append(label)
                            break
            if reached:
                steps[str(row["step"])] = reached
        result[case["key"]] = steps
    return result


def traced_packet(packet, files, behavior, *, canonical=False):
    return {
        **packet,
        "source_steps": execution_index(files, behavior, canonical=canonical),
        "review_rules": (
            "source_steps 是各语句对应的实际源码函数行，按首次到达排序。每问分别对照操作与相应步骤，"
            "逐个检查因果解释提到的方法是否在对应操作中真正执行，勿将准备阶段发生的调用当作后续操作的依据。"
            "内建方法不在追踪范围，涉及语言隐式调用时须根据类型关系及语言语义验证先后次序。"
            "即使已发现一处问题，仍须核完所有问。major 应有能定位的原句和直接反证。"
            "不得自行增加题面未要求的观测，已有可区分行为的实测时，其他等价测法只作 suggestion。"
        ),
    }


def prompt(packet):
    return prompts.header("与起草者隔离的交付审核员") + """
一次核对全部小问。先站在考生角度看两个阶段的可答性、权限和泄露，再读真实源码，逐问核对考官已确认的范围、验证输入与题面是否等价、参考答案及样卷的结论和因果、每项评分依据。检查所有 sources 指向的文件。独立判断，不照抄作者解释。
observations 是固定源码的真实输出，execution 是第二次运行路径。实测只证明这些输入的行为，不证明原因、先后顺序或所有分支。逐句检查私有解释是否符合语言规则和实际调用路径，尤其是委托调用、分派次序、状态变化与未被直接观测的内部机制。静态材料须看源码。若验证程序偷换输入、缺少关键场景或不能证明所问结论，指出具体缺口。不要猜测新的运行结果。
仅报告有具体依据的问题。major 限明确事实错误、关键题意遗漏、不可答、答案泄露或确定会将正确答案判错的规则。易引起评分分歧用 risk，非必要优化用 suggestion。仅考官明确要求互相矛盾时用 decision。允许合理等义表达，不因未复述源码、标识符格式、可选细节或个人偏好阻断。
只返回 JSON。checked 是核对完成的全部小问整数编号。每个问题用 {"question":1,"severity":"major|risk|suggestion|decision","category":"fact|scope|grading|answerability|leak|coverage","description":"具体错处","evidence":"题中原话及源码位置、语言规则或实测证据","suggestion":"最小更正"}，枚举各选一个。
有 decision 返回需考官决定，有 major 返回需核实，均不写 probe。否则通过，需附一个私有试考探针。选一个分值较高且可以明确正误的评分点，before 逐字复制对应 sample 中唯一的短句（含原标点与反引号），不要选 reference。equivalent 同义改写，mistake 仅改变该处关键事实，必须足以在所选评分点扣分。格式如下，替换占位内容和 checked 编号。
{"verdict":"通过","checked":[1,2,3,4,5],"issues":[],"probe":{"question":"q1","mark":"m1","before":"样卷原句","equivalent":"等义句","mistake":"明确错误的句子","basis":"说明为何该错误必须扣分"}}
""" + prompts.json_text(packet)


class CompleteAnswer(facts.Contrast):
    before: str = Field(min_length=2, max_length=1500)
    equivalent: str = Field(min_length=2, max_length=1500)
    mistake: str = Field(min_length=2, max_length=1500)


def probe_for(doc, value):
    raw = dict(value or {})
    key, mid = raw.get("question"), raw.get("mark")
    q = facts.numbered(doc).get(key)
    if not q or mid not in {f"m{i}" for i in range(1, len(q.marks) + 1)}:
        raise ValueError("请选真实的 question 和 mark 编号")
    parts = facts.sample_parts(q) if q.findings else {"sample": dict(text=q.sample)}
    before = raw.get("before")
    if not isinstance(before, str):
        raise ValueError("before 必须是一段样卷原文")
    matches = [(k, p) for k, p in parts.items() if before in p["text"]]
    if len(matches) != 1:
        raise ValueError("before 必须逐字复制选定 sample 中的唯一原句")
    raw["sample"], part = matches[0]
    schema = CompleteAnswer if before == q.sample else facts.Contrast
    return facts.variants_for(q, schema.model_validate(raw), part)


def parse(doc, row):
    result = Review.model_validate(row)
    if sorted(result.checked) != list(range(1, len(doc.questions) + 1)) or any(
        i.question not in result.checked for i in result.issues
    ):
        raise ValueError("必须核完全部真实小问并用 checked 列出编号")
    levels = {i.severity for i in result.issues}
    verdict = (
        "需考官决定"
        if "decision" in levels
        else "需核实" if "major" in levels else "通过"
    )
    if result.verdict != verdict:
        raise ValueError("结论与问题等级不一致，请核实所有问题及严重程度")
    if verdict == "通过":
        result.probe = probe_for(doc, result.probe)["probe"]
    else:
        result.probe = None
    value = result.model_dump()
    if not sources.safe_material(value):
        raise ValueError("审核结果包含不安全的材料")
    return value


def present(packet, result, model=MODEL):
    targets, warnings, issues = {}, [], []
    for item in result["issues"]:
        key = f"q{item['question']}"
        detail = f"第 {item['question']} 问 · {item['description']}（{item['evidence']}）{item['suggestion']}"
        if item["severity"] in ("major", "decision"):
            issues.append(detail)
            targets.setdefault(key, []).append(detail)
        else:
            warnings.append(detail)
    verdict = result["verdict"]
    review = dict(
        verdict=verdict,
        targets=targets,
        issues=issues,
        warnings=warnings,
        fields=[],
        refs=[],
        conclusion={
            "通过": "独立审核已核对题面、源码依据、参考答案、用例和评分规则。",
            "需核实": "发现影响作答或判分的具体问题。",
            "需考官决定": "已确认的命题要求之间存在取舍。",
        }[verdict],
    )
    probe = result["probe"]
    if probe:
        probe = dict(
            **probe,
            anchor=packet["questions"][probe["question"]]["marks"][probe["mark"]][
                "anchor"
            ],
        )
    expanded = any(
        i["severity"] == "risk" and i["category"] == "grading" for i in result["issues"]
    )
    table = dict(
        protocol=PROTOCOL,
        models={"audit": model},
        reused=[],
        contrast=probe,
        profile="expanded" if expanded else "standard",
        questions={
            k: dict(
                observations=v["observations"],
                verdict="需修订" if k in targets else "已核对",
                issues=targets.get(k, []),
            )
            for k, v in packet["questions"].items()
        },
    )
    return table, review


def independent(data, receipt):
    others = [
        data["plan_receipt"],
        data["author_receipt"],
        data.get("adjustment_receipt"),
        data["preliminary"].get("receipt"),
        (data.get("preparation") or {}).get("receipt"),
    ]
    if not receipt["session_hash"] or any(
        r and r["session_hash"] == receipt["session_hash"] for r in others
    ):
        raise RunError("REVIEW_REQUIRED")


def inspect(agent, doc, behavior):
    data = agent.inputs.data
    packet = traced_packet(inputs(data, doc, behavior), agent.inputs.files, behavior)
    result, receipt = agent.ask(
        "final",
        "final",
        prompt(packet),
        lambda row: parse(doc, row),
        lambda _: {s.path for s in doc.sources.values()},
    )
    independent(data, receipt)
    table, review = present(packet, result, receipt["model"])
    proof = dict(
        protocol=PROTOCOL,
        source_steps=True,
        grid_hash=digest(packet),
        result=result,
        context=digest([agent.source, data["skill"], behavior]),
    )
    return proof, table, review, receipt


def verify(material, doc, evidence):
    data = material.data
    proof, behavior, public, receipt = (
        evidence[k] for k in ("checks", "behavior", "public", "review_receipt")
    )
    packet = inputs(data, doc, behavior)
    if proof.get("source_steps"):
        packet = traced_packet(packet, material.files, behavior)
    result = parse(doc, proof["result"])
    table, review = present(packet, result, receipt["model"])
    independent(data, receipt)
    require_tools(receipt["tools"], {s.path for s in doc.sources.values()})
    if (
        not enabled(data)
        or review["verdict"] != "通过"
        or not catalog.bound_receipt(evidence, receipt)
        or proof["context"] != digest([material.source, data["skill"], behavior])
        or proof["grid_hash"] != digest(packet)
        or receipt["input_hash"] != digest(prompt(packet))
        or digest(result) != digest(proof["result"])
        or receipt["output_hash"] != digest(result)
        or public["reviewer"] != receipt["session_hash"]
        or digest(public["verification"]) != digest(table)
        or digest(public["review"]) != digest(review)
        or digest(public["behavior"]) != digest(behavior)
        or public["phases"] != prompts.timing(doc.kind)
    ):
        raise ValueError("独立审核与当前材料不一致")
    return dict(**probe_for(doc, result["probe"]), profile=table["profile"])
