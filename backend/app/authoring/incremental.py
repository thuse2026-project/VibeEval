"""Question-local input bindings and replayable, independent audit receipts."""

import re
from copy import deepcopy
from dataclasses import replace

from sqlalchemy import select

from app.authoring import (
    catalog,
    compact,
    constraints,
    delivery,
    execution,
    facts,
    native,
    observed_claims,
    prompts,
    records,
    sources,
    transitions,
)
from app.authoring.agent import require_tools
from app.authoring.corrections import NumberedSection
from app.authoring.draft import Draft
from app.authoring.opencode import MODEL, RunError
from app.db.models import AuthoringProof, AuthoringRun
from app.exam_flow.types import digest
from app.grading import python_scenarios as scenarios

PROTOCOL = "question-review-3"


def runtime(source, image, doc=None):
    python = native.DRIVER
    if doc is not None:
        python += native.driver_bundle(
            case
            for q in doc.questions
            for case in q.checks
            if isinstance(case, native.PythonCase) and case.protocol
        )
    return digest(
        [
            source,
            image,
            python,
            scenarios.DRIVER,
            execution.DRIVER,
            transitions.DRIVER,
        ]
    )


def previous(agent, image):
    """Use the latest immutable record of this creator/item, including rejections."""
    lease = agent.lease
    with lease.transaction() as (db, job, draft):
        record = db.scalar(
            select(AuthoringProof)
            .join(AuthoringRun, AuthoringRun.id == AuthoringProof.job_id)
            .where(
                AuthoringProof.task_id == lease.task,
                AuthoringProof.item_key == lease.item,
                AuthoringProof.revision <= lease.revision,
                AuthoringProof.role == "validation",
                AuthoringRun.creator == lease.owner,
                AuthoringRun.status == "done",
            )
            .order_by(AuthoringProof.revision.desc(), AuthoringProof.created_at.desc())
            .limit(1)
        )
        if not record:
            return None
        ev = record.evidence
        proof = ev.get("checks", {})
        if (
            proof.get("protocol") != PROTOCOL
            or proof.get("runtime")
            != runtime(
                agent.source, image, Draft.model_validate(agent.inputs.data["document"])
            )
            or record.evidence_hash != digest(ev)
            or record.digest != ev.get("draft")
            or record.revision != ev["public"]["revision"]
        ):
            return None
        old = records.get_snapshot(db, draft, record.revision)
        if (
            digest(old) != record.digest
            or old["scope"] != agent.inputs.data["scope"]
            or old["skill"] != agent.inputs.data["skill"]
        ):
            return None
        saved = deepcopy(ev)
    try:
        verify(
            replace(agent.inputs, data=old),
            Draft.model_validate(old["document"]),
            saved,
            approved=False,
        )
    except (KeyError, IndexError, ValueError, TypeError, AttributeError, RunError):
        return None
    return saved


def reusable_cases(prior, checks, files):
    """Static and legacy controls stay on their normal execution paths."""
    if not prior:
        return {}
    behavior = prior["behavior"]
    cache = {r["key"]: r for r in behavior.get("results", {}).get("checks", [])}
    reused = {}
    for case in checks:
        row = cache.get(case.key)
        if (
            not isinstance(case, native.PythonCase)
            or not row
            or row.get("driver") != digest(native.driver(case))
            or row["plan"] != digest(case.model_dump())
        ):
            continue
        if not row.get("matches") or row["visits"] != behavior["execution"].get(
            case.key
        ):
            continue
        native.check_visits(case, files, row["visits"])
        native.check_origins(case, row)
        reused[case.key] = row
    return reused


def grid(material, doc, behavior, image):
    data = material.data
    packet = compact.traced_packet(
        compact.inputs(data, doc, behavior), material.files, behavior, canonical=True
    )
    fields = packet["fields"]
    if doc.kind == "repository_understanding":
        expected = prompts.align_index(doc.model_copy(deep=True))
        for key in ("U2", "U3"):
            if expected.fields[key] != doc.fields[key]:
                raise ValueError("题目索引需要与当前版本同步")
            fields.pop(key)
    directions = constraints.directions(data)
    shared = dict(
        kind=doc.kind,
        title=doc.title,
        first=doc.first,
        phases=packet["phases"],
        fields=fields,
        plan=data["proposal"]["id"],
        skill=data["skill"],
        runtime=runtime(material.source, image, doc),
        checks=sorted(prompts.required_checks(data)),
        instructions=[d["text"] for d in directions if not d.get("question")],
        sources={
            r: packet["sources"][r] for field in fields.values() for r in field["refs"]
        },
        count=len(doc.questions),
        rules=packet["review_rules"],
    )
    questions = {}
    results = {
        row["key"]: row
        for row in behavior.get("results", {}).get("checks", [])
        if row.get("origins")
    }
    for key, q in facts.numbered(doc).items():
        n = int(key[1:])
        unit = packet["questions"][key]
        # Raw execution lines are preserved for replay. A reviewer receives
        # the indexed functions, observations and exact Python statements.
        for call in unit["calls"]:
            if row := results.get(call["case"]):
                case = next(c for c in q.checks if c.key == call["case"])
                native.check_origins(case, row)
                normal = observed_claims.completions(case.python, row["origins"])
                if normal:
                    call["completed_without_exception"] = normal
                for obs, location in zip(
                    call["prints"],
                    native.outputs_by_line(
                        case.python, row["origins"], protocol=case.protocol
                    ),
                    strict=True,
                ):
                    unit["observations"][obs].update(location)
            if call["case"] in packet["source_steps"]:
                call["execution"] = packet["source_steps"][call["case"]]
        questions[key] = dict(
            **unit,
            binding=digest(q.model_dump(mode="json")),
            topic=packet["outline"][n - 1] if packet["outline"] else None,
            instructions=[d["text"] for d in directions if d.get("question") == n],
            sources={r: packet["sources"][r] for m in q.marks for r in m.refs},
            response=((packet["responses"] or {}).get("retained") or {}).get(key),
        )
        # Only new approvals carry this field. Keep legacy proof grids identical.
        if requirement := data.get("question_requirements", {}).get(key):
            questions[key]["requirement"] = deepcopy(requirement)
    # A reference to another answer joins their review scopes. When the
    # dependency is ambiguous, invalidate the set instead of guessing edges.
    if any(
        re.search(
            r"上[一个]?问|前[一两几]?问|下[一个]?问|第\s*[一二三四五1-5]\s*问|\b[qQ][1-5]\b|沿用上|如上所述|previous question",
            prompts.json_text(
                q.model_dump(include={"body", "reference", "sample", "marks"})
            ),
        )
        for q in doc.questions
    ):
        shared["linked"] = digest(questions)
    return dict(shared=shared, questions=questions)


def coverage_refs(packet):
    """Only the affected questions owe evidence, local to their own sample."""
    return {
        key: unit["observations"] or unit["marks"]
        for key, unit in packet["questions"].items()
        if unit.get("requirement")
    }


def coverage_prompt(packet):
    refs = coverage_refs(packet)
    if not refs:
        return ""
    example = {k: min(v) + " …" for k, v in refs.items()}
    return (
        "逐问对照 requirement 中的考官原话。updates 是按时间追加的更改，最新明确变更优先，已替换的旧要求不算冲突，"
        "不能用其他题号代替。检查实测输入能否区分要求的行为与相似行为，不能只看函数名。"
        "题号错位、实测与明确要求冲突或漏掉必考行为时，列 major 的 scope 或 coverage，"
        "引用原话和具体反证。不要因可选细节阻断。\n"
        "在同一返回对象顶层另加 coverage，逐问用本问实际观测编号（静态问用评分编号）"
        "和一句话解释证据，已列阻断问题的问可以省略。结构示意 "
        + prompts.json_text({"coverage": example})
        + "。\n"
    )


def coverage(packet, issues, supplied):
    refs = coverage_refs(packet)
    blocked = {
        f"q{i['question']}" for i in issues if i["severity"] in ("major", "decision")
    }
    if not refs and supplied is None:
        return {}
    if supplied is None:
        supplied = {}
    if not isinstance(supplied, dict) or set(supplied) - packet["questions"].keys():
        raise ValueError("coverage 只能引用当前审核批次中的题号")
    if set(refs) - blocked - supplied.keys():
        raise ValueError("请核对指定题号的考官原话和实际证据")
    # An optional note on a peer is not a substitute for required evidence.
    # Only keep explicit obligations. Findings are checked independently.
    supplied = {k: v for k, v in supplied.items() if k in refs}
    for key, explanation in supplied.items():
        if not isinstance(explanation, str):
            raise ValueError("用一行文字说明考官要求与实际证据的关系")
        ids = set(
            re.findall(r"(?<![A-Za-z0-9_])[om][1-9][0-9]*(?![A-Za-z0-9_])", explanation)
        )
        if (
            not ids.intersection(refs[key])
            or not ids
            <= (
                packet["questions"][key]["marks"].keys()
                | packet["questions"][key]["observations"].keys()
            )
            or len(explanation.strip()) < 8
        ):
            raise ValueError(
                f"{key} 的说明需引用本问真实编号 {'、'.join(refs[key])} 和具体理由"
            )
    return supplied


def contrast_options(questions):
    """Only offer exact, unique spans. A wrong sample must preserve other facts."""
    from app.grading.answer_passages import index

    samples = {
        k: v["sample"] for k, v in questions.items() if isinstance(v.get("sample"), str)
    }
    choices = {
        k: {
            code: s
            for code, s in pieces.items()
            if len(s.strip()) >= 2 and samples[k].count(s) == 1
        }
        for k, pieces in index(samples).items()
    }
    return {
        k: v
        for k, v in choices.items()
        if v and not (len(v) == 1 and samples[k] in v.values())
    }


def broad_contrast(packet, probe):
    """Old verified packets can have a whole-answer replacement for a single point."""
    if not probe or packet.get("segments"):
        return False
    key = probe["question"]
    unit = packet["questions"].get(key) or {}
    original = unit.get("sample")
    return bool(
        isinstance(original, str)
        and probe.get("before") == original
        and len(probe["mistake"]) * 2 < len(original)
        and contrast_options({key: unit})
    )


def needs_contrast_refresh(evidence):
    checks = evidence.get("checks") or {}
    if checks.get("protocol") != PROTOCOL:
        return False
    chosen = checks.get("result", {}).get("probe")
    return bool(
        chosen
        and any(
            chosen["question"] in b["active"] and broad_contrast(b["packet"], chosen)
            for b in checks["batches"]
        )
    )


def request(packet):
    keys = list(sorted(packet["questions"]))
    head = prompts.header("独立交付审核员，与命题会话隔离") + """
平台已检查结构、分值、权限、用例完整性，已验证每个实测输出和复跑路径。只核对本批 questions 中各问，其他问没有变更，不要假设缺题。
结合 shared 的约束逐问独立检查题意与考点、可答性、防泄露、真实源码、程序输入与题干是否一致、参考及样卷因果、各评分条件是否正确。observations 是实测，calls.execution 是本次运行路径，不能推断未测分支。不得要求添加题外情形、重复验证同一事实或指定等价措辞。
issues 每项格式 {"question":1,"severity":"major|risk|suggestion|decision","category":"fact|scope|grading|answerability|leak|coverage","description":"具体影响","quote":"问题原句","evidence":"直接反证与源码行号、观测编号或明确冲突的约束","suggestion":"最小更正"}。
major 仅限有直接反证且影响正确作答或判分的硬错误。quote 必须逐字复制有问题的短句（遗漏则引用题目要求原句），evidence 明确指出矛盾，不得推测。评分边界、可选解释和证据可更充分仅为 risk 或 suggestion。仅互斥的考官要求用 decision。无问题 issues=[]。有 decision 或 major 时 probe=null。结论由平台按等级计算。
"""
    if packet.get("segments"):
        instruction = (
            "否则只选 segments 中一个有明确给分依据的作答片段。segment 填原编号。平台保持其他片段不动。"
            "只写该片段的同义替换和一处事实写错的替换，保留片段中其他结论、编号、标点，不要写整问答案。"
            "选不与别处重复、能明确判分的事实。不要提判分或试考。\n"
        )
        example = (
            '"segment":"q1.001","equivalent":"同义片段","mistake":"一处错误的片段"'
        )
    else:
        instruction = "否则选本批一个能确定扣分的关键评分点，写试考对照。理解题 equivalent 和 mistake 分别给出该问完整等义作答、完整错答。错答只改变此项对应的一个事实，所有位置和推导统一改成同一个误解，保留其他事实，不可同时出现正确与错误两种说法。不要提判分或试考，不要写 before。审阅题改为仅替换一项发现的一个完整字段，另写 before 为该字段原文。\n"
        example = '"equivalent":"完整同义答案","mistake":"完整错误答案"'
    return (
        head
        + instruction
        + "仅交 JSON，checked 必须恰为 "
        + prompts.json_text([int(k[1:]) for k in keys])
        + '，格式 {"checked":[1],"issues":[],"probe":{"question":"q1","mark":"m1",'
        + example
        + ',"basis":"说明对应依据与扣分理由"}}。\n'
        + coverage_prompt(packet)
        + prompts.json_text(packet)
    )


def strings(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from strings(child)
    elif isinstance(value, str):
        yield value


def parse(doc, packet, row):
    raw = deepcopy(row)
    supplied = raw.pop("coverage", None)
    for item in raw["issues"]:
        quote = item.pop("quote", "")
        if item["severity"] == "decision":
            other = item.pop("conflict", "")
            instructions = (
                packet["shared"]["instructions"]
                + packet["questions"][f"q{item['question']}"]["instructions"]
            )
            if not (
                quote
                and other
                and quote != other
                and all(
                    any(fragment in text for text in instructions)
                    for fragment in (quote, other)
                )
            ):
                raise ValueError(
                    "decision 必须逐字引用考官两项互斥要求 quote 和 conflict。技术事实由实测与源码核实，不能代替考官要求。"
                )
            item["evidence"] = f"与「{other}」冲突。{item['evidence']}"
        if item["severity"] in ("major", "decision"):
            unit = packet["questions"][f"q{item['question']}"]
            if (
                not isinstance(quote, str)
                or len(quote.strip()) < 2
                or not any(quote in s for s in strings([unit, packet["shared"]]))
                or len(item["evidence"].strip()) < 8
                or quote == item["evidence"]
            ):
                raise ValueError(
                    "阻断项须提供可定位的原句 quote 和独立的具体反证 evidence，评分分歧写 risk。"
                )
            item["evidence"] = f"「{quote}」{item['evidence']}"
    levels = {i["severity"] for i in raw["issues"]}
    raw["verdict"] = (
        "需考官决定"
        if "decision" in levels
        else "需核实" if "major" in levels else "通过"
    )
    value = compact.Review.model_validate(raw)
    if sorted(value.checked) != sorted(int(k[1:]) for k in packet["questions"]) or any(
        i.question not in value.checked for i in value.issues
    ):
        raise ValueError("必须逐问核对本批全部编号，不能重复或遗漏")
    if value.verdict != "通过":
        value.probe = None
    else:
        p = dict(value.probe or {})
        if p.get("question") not in packet["questions"]:
            raise ValueError("请选择本批实际审核的一个评分点")
        q = facts.numbered(doc)[p["question"]]
        if packet.get("segments"):
            choices = packet["segments"].get(p["question"], {})
            selected = p.pop("segment", None)
            if not isinstance(selected, str) or selected not in choices:
                raise ValueError("segment 必须是同一道小问的作答片段编号")
            p["before"] = choices[selected]
        elif not q.findings:
            p["before"] = q.sample
        elif p.get("before") not in [v["text"] for v in facts.sample_parts(q).values()]:
            raise ValueError("before 需为对应发现一个完整字段的原文")
        value.probe = compact.probe_for(doc, p)["probe"]
    result = value.model_dump()
    try:
        alignment = coverage(packet, result["issues"], supplied)
    except ValueError as exc:
        raise NumberedSection(
            {"coverage": str(exc) + "。" + coverage_prompt(packet)},
            {"coverage": ("coverage",)},
        ) from None
    if alignment:
        result["coverage"] = alignment
    if not sources.safe_material(result):
        raise ValueError("审核材料不安全")
    return result


def carry(current, prior, effort, model=MODEL):
    if not prior:
        return []
    selected = []
    refresh = (
        prior["checks"]["result"]["probe"]["question"]
        if needs_contrast_refresh(prior)
        else None
    )
    for batch in prior["checks"]["batches"]:
        packet = batch["packet"]
        if (
            digest(packet["shared"]) != digest(current["shared"])
            or batch["receipt"].get("model", MODEL) != model
            or batch["receipt"].get("effort", "none") != effort
        ):
            return []
        active = [
            key
            for key in batch["active"]
            if key != refresh
            and key in current["questions"]
            and digest(packet["questions"][key]) == digest(current["questions"][key])
        ]
        if active:
            selected.append({**batch, "active": active})
    return selected


def combine(doc, current, batches, revision):
    issues, probe, reused = [], None, []
    aligned = {}
    seen = set()
    for entry in batches:
        active = set(entry["active"])
        if (
            not active
            or active & seen
            or len(active) != len(entry["active"])
            or entry["revision"] > revision
        ):
            raise ValueError("重复或无效的审核范围")
        seen.update(active)
        if entry["revision"] < revision:
            reused.extend(active)
        result = entry["result"]
        aligned.update(
            {k: v for k, v in result.get("coverage", {}).items() if k in active}
        )
        issues.extend(i for i in result["issues"] if f"q{i['question']}" in active)
        if result["probe"] and result["probe"]["question"] in active:
            probe = result["probe"]
    if seen != set(current["questions"]):
        raise ValueError("审核未覆盖全部问题")
    levels = {i["severity"] for i in issues}
    verdict = (
        "需考官决定"
        if "decision" in levels
        else "需核实" if "major" in levels else "通过"
    )
    result = compact.parse(
        doc,
        dict(
            verdict=verdict,
            checked=list(range(1, len(seen) + 1)),
            issues=issues,
            probe=probe,
        ),
    )
    table, review = compact.present(current, result, batches[-1]["receipt"]["model"])
    for key, explanation in coverage(current, issues, aligned).items():
        table["questions"][key]["alignment"] = explanation
    table.update(protocol=PROTOCOL, reused=sorted(reused))
    return table, review, result


def inspect(agent, doc, behavior, image, prior):
    current = grid(agent.inputs, doc, behavior, image)
    revision = agent.lease.revision
    profile = agent.inputs.checkpoint.get("profile") or {}
    batches = carry(current, prior, agent.effort, profile.get("audit_model", MODEL))
    reused = {k for b in batches for k in b["active"]}
    pending = sorted(current["questions"].keys() - reused)
    if pending:
        packet = dict(
            shared=current["shared"],
            questions={k: current["questions"][k] for k in pending},
            platform=(
                "所选文件和固定运行环境是本题唯一范围，禁止假设另有依赖、其他安装或实现。"
                "实测执行位置按文件路径归组，仅组内按行首次到达排序，不能据此推断跨文件调用顺序。"
                "decision 必须用 quote 和额外的 conflict 分别逐字引用 instructions 的两条互斥原话。"
                "环境和技术判断不由考官决定。对无反证的假设不要报错，有实际风险则用 risk。"
                "observations 中 expression 和 actual 是同一次实测的输出语句和结果。"
                "未进入的异常或条件分支没有输出。不要按程序中 print 的书写次序重排结果。"
                "平台实测与考生只读作答是不同的权限，禁止考生运行不限制平台核验。"
                "instructions 和 requirement 是考官历史要求及修改意见，引用的旧稿措辞不能当作现稿内容。"
                "指出题面事实错误时，须能在当前 body 中直接找到相关表述，区分对象身份和状态变化。"
            ),
        )
        if doc.kind == "repository_understanding" and (
            choices := contrast_options(packet["questions"])
        ):
            packet["segments"] = choices
        result, receipt = agent.ask(
            "final",
            "final",
            request(packet),
            lambda row: parse(doc, packet, row),
            lambda _: {
                v["path"]
                for unit in [packet["shared"], *packet["questions"].values()]
                for v in unit["sources"].values()
            },
        )
        compact.independent(agent.inputs.data, receipt)
        batches.append(
            dict(
                revision=revision,
                active=pending,
                packet=packet,
                result=result,
                receipt=receipt,
            )
        )
    else:
        agent.lease.step("reuse_audit")
    table, review, result = combine(doc, current, batches, revision)
    checks = dict(
        protocol=PROTOCOL,
        grid_hash=digest(current),
        batches=batches,
        result=result,
        runtime=runtime(agent.source, image, doc),
        behavior_hash=digest(behavior),
    )
    return checks, table, review, batches[-1]["receipt"]


def verify(material, doc, evidence, *, approved=True):
    proof, public, behavior = (
        evidence["checks"],
        evidence["public"],
        evidence["behavior"],
    )
    current = grid(material, doc, behavior, public["image"])
    batches = proof["batches"]
    if not batches or len(batches) > len(doc.questions):
        raise ValueError("独立审核批次不完整")
    for batch in batches:
        packet, receipt, result = batch["packet"], batch["receipt"], batch["result"]
        if "segments" in packet:
            options = contrast_options(packet["questions"])
            probe = result.get("probe")
            if packet["segments"] != options or (
                probe
                and probe["before"] not in options.get(probe["question"], {}).values()
            ):
                raise ValueError("试考对照与封存样卷片段不一致")
        compact.independent(material.data, receipt)
        delivered = receipt.get("delivery")
        prompt, attachment = delivery.prepare(
            material,
            "final",
            request(packet),
            legacy=isinstance(delivered, dict) and delivered.get("mode") == "inline-v1",
        )
        if delivered is None:
            # Old large-file receipts carry real read events, regardless of
            # how much material fits in today's inline delivery.
            prompt, attachment = request(packet), None
        if not attachment:
            require_tools(
                receipt["tools"],
                {
                    v["path"]
                    for unit in [packet["shared"], *packet["questions"].values()]
                    for v in unit["sources"].values()
                },
            )
        typed = compact.Review.model_validate(
            {k: v for k, v in result.items() if k != "coverage"}
        )
        normalized = typed.model_dump()
        alignment = coverage(packet, result["issues"], result.get("coverage"))
        if alignment:
            normalized["coverage"] = alignment
        if (
            not catalog.bound_receipt(evidence, receipt)
            or receipt.get("delivery") != attachment
            or receipt["input_hash"] != digest(prompt)
            or receipt["output_hash"] != digest(result)
            or digest(normalized) != digest(result)
            or sorted(typed.checked) != sorted(int(k[1:]) for k in packet["questions"])
            or any(i.question not in typed.checked for i in typed.issues)
            or (typed.probe and typed.probe["question"] not in packet["questions"])
            or digest(current["shared"]) != digest(packet["shared"])
            or any(
                digest(current["questions"][k]) != digest(packet["questions"][k])
                for k in batch["active"]
            )
        ):
            raise ValueError("审核输入、范围或回执不一致")
    table, review, result = combine(doc, current, batches, public["revision"])
    last = batches[-1]["receipt"]
    if (
        not compact.enabled(material.data)
        or (approved and review["verdict"] != "通过")
        or proof["runtime"] != runtime(material.source, public["image"], doc)
        or proof["grid_hash"] != digest(current)
        or proof["behavior_hash"] != digest(behavior)
        or digest(proof["result"]) != digest(result)
        or last != evidence["review_receipt"]
        or public["reviewer"] != last["session_hash"]
        or digest(public["verification"]) != digest(table)
        or digest(public["review"]) != digest(review)
        or digest(public["behavior"]) != digest(behavior)
        or public["phases"] != prompts.timing(doc.kind)
    ):
        raise ValueError("审核证据与当前版本不一致")
    if result["probe"]:
        return dict(**compact.probe_for(doc, result["probe"]), profile=table["profile"])
