"""Apply small independent review fixes without regenerating unchanged checks."""

import re
from copy import deepcopy

from app.authoring import alignment, constraints, examples, native, prompts, transitions
from app.authoring.corrections import Parts, RevisionParts
from app.authoring.draft import Draft, Question
from app.exam_flow.types import digest


def applicable(data, feedback, checkpoint):
    return bool(
        data.get("document")
        and data["kind"] in ("repository_understanding", "code_review")
        and (
            (feedback or {}).get("verdict") == "需核实"
            or (feedback or {}).get("stage") in ("permissions", "explanation", "trial")
        )
        and ((checkpoint.get("cycle") or 0) > 1 or checkpoint.get("continue_review"))
        and not checkpoint.get("revision_issues")
        and not checkpoint.get("questions")
    )


def review_targets(document, feedback, question=None):
    """Group prior review findings without widening a scoped edit."""
    count = len(document["questions"])
    targets = {}
    # Issued by the platform from verified, question-local IDs. Quoted
    # statements may mention another question, and never expand edit scope.
    if feedback.get("targets"):
        targets = {
            key: list(reasons)
            for key, reasons in feedback["targets"].items()
            if not question or key == f"q{question}"
        }
    for issue in () if targets else feedback.get("issues", []):
        numbers = re.findall(r"第\s*([1-5])\s*问", issue)
        for number in numbers:
            if int(number) <= count and (not question or int(number) == question):
                targets.setdefault(f"q{number}", [])
    for findings in (
        feedback.get("conflicts", {}),
        prompts.delivery_conflicts(document),
    ):
        for key, issue in findings.items():
            if question and key != f"q{question}":
                continue
            reasons = targets.setdefault(key, [])
            if issue not in reasons:
                reasons.append(issue)
    return targets


def editable_document(data, question):
    doc = deepcopy(data["document"])
    limited = (data.get("decision") or {}).get("review_scope")
    summary = prompts.verified_summary(data) if not question and not limited else None
    if summary:
        field = doc["fields"]["C2"]
        prefix = prompts.KIND_NAMES[data["kind"]] + " · "
        original = (prefix + data["proposal"]["summary"])[:1600]
        if field == dict(value=original, source="考官", refs=[]):
            field["value"] = (prefix + summary)[:1600]
    return doc


def displayed_checks(question):
    return [
        dict(operations=prompts.operations(c), expected=c.expected)
        for c in question.checks
    ]


def required_examples(data, draft, targets):
    """Repair a stale duplicated test without collapsing two distinct inputs."""
    replace = constraints.input_conflicts(draft, constraints.input_limits(data))
    conflicts = alignment.input_conflicts(draft)
    if not conflicts:
        return replace
    calls = {
        f"q{i}": digest(native.program(q.checks[0].model_dump()))
        for i, q in enumerate(draft.questions, 1)
        if len(q.checks) == 1
    }
    for key, reason in conflicts.items():
        if key not in targets:
            continue
        repeated = [
            k for k, signature in calls.items() if k != key and signature == calls[key]
        ]
        if repeated:
            replace[key] = (
                reason
                + " 旧检查与 "
                + "、".join(repeated)
                + " 完全重复。保留已确认的不同考点，依据题面更换检查。"
            )
    return replace


def has_fixed_evidence(agent, feedback, review):
    """A proven mismatch in prose is not a reason to change the experiment."""
    from app.authoring import observed_claims

    data = agent.inputs.data
    prior = data.get("preparation")
    if (
        not review
        or feedback.get("stage") != "explanation"
        or not prior
        or prior.get("repeat")
        or any(v.get("required") for v in review.values())
        or not set(review) <= prior["cases"].keys()
        or not examples.matches(prior, Draft.model_validate(data["document"]), agent)
    ):
        return False
    verified = observed_claims.proposal_conflicts(data["document"], prior)
    return all(
        k in verified and verified[k] == feedback.get("conflicts", {}).get(k)
        for k in review
    )


def repair_probes(data, feedback, question):
    """Only behavioral issues in editable executable questions need a tool turn."""
    decision = data.get("decision") or {}
    if (
        decision.get("marks_only")
        or decision.get("retain_examples")
        or feedback.get("stage") in ("permissions", "trial")
    ):
        return {}
    doc = data["document"]
    targets = review_targets(doc, feedback, question)
    required = required_examples(data, Draft.model_validate(doc), targets)
    allowed = decision.get("review_scope") or prompts.required_checks(data)
    observations = feedback.get("measured") or {}
    review = {}
    for i, part in enumerate(doc["questions"], 1):
        key = f"q{i}"
        if i not in allowed or key not in targets or not part["checks"]:
            continue
        if not any(c.get("protocol") in native.PROTOCOLS for c in part["checks"]):
            continue
        review[key] = dict(
            body=part["body"],
            programs=[c["python"] for c in part["checks"] if "python" in c],
            measured=observations.get(key, {}),
            concerns=targets[key],
            required=required.get(key),
        )
    return review


def request(data, feedback, question, *, prepared=None):
    current = editable_document(data, question)
    # Keep the read-only display out of the editable representation. The
    # editor receives the same Python expressions as the independent reader.
    draft = Draft.model_validate(current)
    calls = {}
    for i, q in enumerate(draft.questions, 1):
        current["questions"][i - 1].pop("checks", None)
        if q.checks:
            calls[f"q{i}"] = displayed_checks(q)
    packet = prompts.manuscript_context(data)
    packet.update(
        previous=prompts.with_source_ranges(current),
        readonly_calls=calls,
        feedback=feedback,
        rules=prompts.platform_facts(),
    )
    # Preserve the original rejection and every target. A mechanically
    # contradictory suggestion must not become a replacement answer.
    cautions = [
        dict(issue=i, reason=conflict)
        for i, issue in enumerate(feedback.get("issues", []), 1)
        if (conflict := alignment.literal_contradiction(issue))
    ]
    if cautions:
        packet["review_cautions"] = cautions
    if feedback.get("transitions"):
        packet["transition_note"] = transitions.INSTRUCTION
    if feedback.get("contrast"):
        packet["grading_note"] = (
            "隔离试考暴露了判分歧义。contrast.probe 中 before 为原文，equivalent 和 mistake 是两种替换，"
            "先独立核对它们是否真的等价或有误。只对所选评分点补足实质判据、可接受的等价说明及部分分边界。"
            "如果所谓误解仍有正确理由，保留正确评分要求，精简试答为结果一句和独立理由一句，避免对同一条件重复解释。"
            "不要把试考原文或变体当成给分关键词，不可为了试考通过改分值或泄露答案。"
        )
    # The prompt's call notation is intentionally not a runnable Scenario.
    packet["required_updates"] = review_targets(data["document"], feedback, question)
    packet["must_change"] = list(required_changes(data["document"], feedback))
    replace = required_examples(data, draft, packet["required_updates"])
    if replace:
        packet["replace_examples"] = replace
    if prepared:
        packet["verified_examples"] = examples.packet(prepared)
        packet["changed_programs"] = [
            key
            for key, cases in prepared["cases"].items()
            if cases != data["document"]["questions"][int(key[1:]) - 1]["checks"]
        ]
        # Do not send old outputs alongside the newly selected inputs.
        packet["feedback"] = {
            k: v
            for k, v in feedback.items()
            if k not in ("measured", "execution", "transitions")
        }
        packet["readonly_calls"] = {
            k: v for k, v in calls.items() if k not in prepared["cases"]
        }
        packet.pop("replace_examples", None)
    scope = (
        f"本次只修订第 {question} 问，只能交 q{question} 和该问需要新增的 sources。"
        if question
        else "允许的顶层键为 sources、first、fields 以及需要修改的 q1、q2 等实际题号。"
        "first 是第一阶段公开材料，只提示约定范围，不揭示考点和题目。fields 仅可改 C3、C5 和对应题型的非派生字段。"
    )
    if (data.get("decision") or {}).get("marks_only"):
        scope += "本次仅允许修订该问 marks、refs 及 reference 中的评分说明，不能改变试考作答、题面或用例。"
    if (data.get("decision") or {}).get("retain_examples"):
        scope += "本次保留全部验证程序与输入，禁止提交 examples 或 checks。优先落实 feedback.examiner_note 的具体要求，结合实测修订解释、样卷和评分标准，保留未涉及的小问。"
    if limited := (data.get("decision") or {}).get("review_scope"):
        allowed = [question] if question else limited
        scope = (
            "仅可提交 sources 新增依据和下列审核涉及的小问："
            + "、".join(f"q{i}" for i in allowed)
            + "。其余问题、公共材料、评分总分和未涉及的内容保持原样。不要提交 first 或 fields。"
        )
    return (
        prompts.header("主命题 Agent，按独立终审修订当前草稿")
        + prompts.read_manifest(data, previous=True)
        + """
逐项重新 read 核对 feedback。遵循已确认考点和题量。审核意见也可能出错，以实际源码和平台规则为准。
如有 review_cautions，它标出第几条反馈里的字面矛盾，可能是审核误判，也可能是对旧稿的引文。核对原句与实测后给出明确结论，不能把疑问、相互矛盾的解释或待核实的修改建议写入材料。
previous 是现稿。只交必要变更，不要重写整份题，未提交的字段及检查会原样保留。平台会核对全部依赖，对变更范围复验和独立复审。
平台已按确认的范围维护 C2，U2 和 U3 将随题目同步更新，勿提交这些字段。检查 C5 等评分说明，不能把平台实测写成要求或允许考生自行运行。独立预测或复核的理由不属于题稿，勿模仿或修改，平台会重新核验。
逐问处理 feedback.issues，required_updates 列出不能遗漏的题号和依据。只有 must_change 中的平台检查冲突必须改正。readonly_calls 仅供核对，其中 expected 是草稿预期，只有 feedback.measured 中的 actual 才是已核对的实测，不能将其他意见当成实测。先核对每个变量经赋值后的真实输入，再说明调用效果与具体命中分支，不要只改结果数字。平台负责运行，文字题只要求考生阅读源码、推演和作答。
纠正所有受影响的表述，但不要添加未经要求的中间状态、逐字符解读、源码行号或整段正则转录。用简短、准确、足以解释给分依据的事实。区分对当前输入成立与对任意输入成立。引用行号写在 sources，放在 refs 中供核对。
检查修改后的题面是否仍满足已确认的场景和对象数量。多个操作可属于同一来源。评分点与参考答案对部分分的口径必须一致。除非题目明确要求，动态生成的规则用中文说明实际效果，不默写正则。未改变输出时不能仅凭结果推断匹配与否，不猜测其他字符的性质。核实每条反馈涉及的全部字段，一次提交所有必要修正。
若整条小问的审核意见均有事实错误，本问完全无需修改，可以交 {"q2":{"keep":{"basis":"保留理由，指出原文、源码或实测中可复核的具体依据","refs":["s1"]}}}。keep 必须单独使用，引用已有证据，交给独立审核再次判断。权限不符必须修正，不接受 keep。
"""
        + scope
        + prompts.MARK_INDEPENDENCE
        + """
例如只需补充评分依据时：{"sources":{"r_add":{"path":"file.py","start":20,"end":25}},"q2":{"refs":{"existing_mark_key":["s1","r_add"]}}}
sources 仅放新证据，编号以 r 开头，不能重复提交或覆盖已有 ID，每段最多80行。每条只写 path、start、end，平台提取原文，不输出 quote。每个 refs 列表为对应评分点的完整引用，1 至 4 个编号，能覆盖核心实现即可。
若被退回的原因是引用缺失，逐项核对该问内所有评分点，不要只处理被点名的一项。针对各自的得分事实，补齐决定结果的选项默认值、触发分支、实际实现和产生结果的语句，不能只引调用点。已足够的引用不动，不能扩大修订题号或给无关评分点堆砌引文。
同一评分点涉及多段时，先把同文件的必要语句按行号排序，把相邻的实现合成紧凑的连续区间（每段含首尾最多 80 行），可用新范围替换被完全包含的旧引用，核对覆盖面后再提交至多 4 个引用。若题面给出了本应评分的结果，保留调用、输入和作答任务，把带有结果的设问改成中性问法。
优先仅交实际改动项，例如 {"q2":{"mark_changes":{"m1":{"anchor":"该项新判分条件"}}}}。按原评分键提交修改的 anchor、points 或 refs，其余继承。只改引文也可单独交 refs。增删评分项才交完整 marks 数组（含 key、anchor、points、refs）。三种方式仅选一种。
必要时在 qN 中替换 body、reference、sample（代码审阅用 findings）。小问标题未变时省略 title，修改标题时写在 qN 内部。不得在顶层写 title。每项 marks.points 必须是正整数，增加评分项须在本问原总分内重新分配分数，禁止零分项。正文和试考作答不要堆砌判分说明。
多问修订的结构为 {"q2":{"reference":"完整内容","sample":"完整内容"},"q3":{"reference":"完整内容"}}。正则或代码中的反斜杠一律转义为双反斜杠。只写有实际变动的字段。
"""
        + (
            """
verified_examples 是本轮唯一的固定操作和真实结果，逐项对照 measured 修正题面、参考、试答和判分。审核意见仅针对旧稿，和实测矛盾的地方必须以源码和实测为准。禁止提交 examples、checks 或 expected。平台会附上程序。
以 printed 每行的 expression、actual 为一组核对。先独立核对所有涉及的原句，若列出的输出正确而解释相反，就改解释，不能保留与结果矛盾的推理。核对程序中每次赋值是否创建了新对象，不能假设所有变量都指向同一个对象。
completed_without_exception 中的调用均已正常完成。不要把未执行的 except 或旧稿的假设写成事实。题面不暗示是否报错。考官约束优先于旧方案或旧稿，避免额外场景。
changed_programs 中的每问必须交完整 body、reference、marks 和 sample（审阅题用 findings）。未改变程序时仅提交必要变更或有依据的 keep。不要把异常分支当作每次都会执行。
"""
            if prepared
            else """
replace_examples 列出的每一问都必须更换操作，原检查违反考官约束，不能沿用。其他问仅当输入或行为本身有误、不能体现已确认的考点时才更换检查。
确需替换操作时，必须在该问同时提交完整的 body、reference、marks、sample 或 findings 和 examples 数组。
examples 交原生 Python，如 "examples":[{"python":"from real_module import transform\\nprint(transform(1))","expected":[{"value":2}]}]。用实际仓库完整模块名，每次顶层 print 只观测一个源自仓库的值，异常预期写 {"raised":"异常类名"}，平台捕获后继续。不得提交 checks、operations 或输出常量。减少输入数也须提交新 examples。
"""
        )
        + """
输出单个变更 JSON 对象，禁止输出 questions 数组。C1、C2、C4 和仓库理解 U2、U3 由平台维护。
"""
        + prompts.json_text(packet)
    )


def allocate_marks(data, number, marks, total):
    """Allocate positive relative weights within a fixed question total."""
    weights = [m.get("points") for m in marks]
    if (
        not weights
        or len(weights) > total
        or any(type(n) is not int or not 1 <= n <= 100 for n in weights)
    ):
        return
    if sum(weights) == total or (data.get("decision") or {}).get("marks_only"):
        return
    if data.get("review_policy") not in ("source-review-2", "material-v1"):
        return
    if constraints.for_question(data, number).get("mark_points") or any(
        re.search(r"\d+\s*分(?!钟|之)|分值|配分|权重", text)
        for text in [data["goal"], *prompts.requirements(data)]
    ):
        return
    # Give every criterion a floor of one and conserve the approved total.
    # Largest remainder, with ties resolved by the original mark order.
    denominator = sum(weights)
    allocations = [max(1, w * total // denominator) for w in weights]
    while sum(allocations) != total:
        sign = 1 if sum(allocations) < total else -1
        index = max(
            (i for i, v in enumerate(allocations) if sign == 1 or v > 1),
            key=lambda i: sign * (weights[i] * total - allocations[i] * denominator),
        )
        allocations[index] += sign
    for mark, points in zip(marks, allocations, strict=True):
        mark["points"] = points


def inherit_partial_marks(original, patch):
    """Resolve an unambiguous, under-total edit by existing rubric IDs.

    A common response to a request to correct one criterion is a one-row
    array with its original weight. Treating the row as a fresh set of
    weights would silently give it the entire question. A full replacement
    must describe the intended total or introduce genuinely new criteria.
    """
    rows = patch.get("marks")
    if (
        not isinstance(rows, list)
        or not 0 < len(rows) < len(original)
        or any(k in patch for k in ("mark_changes", "weights", "refs", "examples"))
        or not all(isinstance(r, dict) and isinstance(r.get("key"), str) for r in rows)
    ):
        return
    edits = {r["key"]: r for r in rows}
    keys = {m["key"] for m in original}
    if len(edits) != len(rows) or not edits.keys() < keys:
        return
    total = sum(m["points"] for m in original)
    if (
        all(type(r.get("points")) is int for r in rows)
        and sum(r["points"] for r in rows) == total
    ):
        return
    merged = [{**m, **edits.get(m["key"], {})} for m in original]
    if (
        any(type(m["points"]) is not int for m in merged)
        or sum(m["points"] for m in merged) != total
    ):
        raise ValueError(
            "评分点只返回了一部分且分数不平衡。请用 mark_changes 保留其余评分点，或提交总分正确的完整 marks。"
        )
    patch["marks"] = merged


def change_question(data, files, number, old, patch):
    if isinstance(patch, dict):
        inherit_partial_marks(old["marks"], patch)
        prompts.merge_marks(old["marks"], patch)
    if isinstance(patch, dict) and "weights" in patch:
        decision = data.get("decision") or {}
        if (
            set(patch) != {"weights"}
            or not decision.get("marks_only")
            or decision.get("question") != number
        ):
            raise ValueError("仅在单问调分时单独提交 weights。")
        patch = {"marks": prompts.weighted_marks(old["marks"], patch["weights"])}
    if (
        isinstance(patch, dict)
        and "checks" in patch
        and "examples" not in patch
        and old.get("checks")
    ):
        # A verbatim echo of the read-only call display is not a replacement.
        # Reject changed values, changed calls and display-only rewrites.
        shown = displayed_checks(Question.model_validate(old))
        if digest(patch["checks"]) == digest(shown):
            patch.pop("checks")
    if not isinstance(patch, dict) or not patch or "checks" in patch:
        raise ValueError(
            "checks 是只读展示，不能提交。若输入改变请同时提交 body、reference、marks、"
            "sample 或 findings 及含 python、expected 的 examples 数组。"
        )
    if (data.get("decision") or {}).get("retain_examples") and "examples" in patch:
        raise ValueError("本次仅修订材料，须保留现有验证程序")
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
    marks = patch.get("marks")
    if isinstance(marks, list) and all(isinstance(m, dict) for m in marks):
        total = sum(m["points"] for m in old["marks"])
        allocate_marks(data, number, marks, total)
        points = [m.get("points") for m in marks]
        if any(type(p) is not int or p < 1 for p in points):
            raise ValueError(
                f"每项 marks.points 必须为正整数，新增评分项须在本问原总分 {total} 内重新分配，不能写零分。"
            )
        if sum(points) != total:
            raise ValueError(
                f"本问分值 {points} 合计 {sum(points)} 分，应为 {total} 分。请按已确认的分值修正。"
            )
    return Question.model_validate({**old, **patch}).model_dump(mode="json")


def required_changes(document, feedback):
    # Model objections require a response. Only a deterministic contradiction
    # (including a failed controlled grading trial) precludes a rebuttal.
    return {**feedback.get("conflicts", {}), **prompts.delivery_conflicts(document)}


def reviewed_patch(data, files, row, question, feedback, *, prepared=None):
    """A partial response must not consume a full validation cycle."""
    targets = review_targets(data["document"], feedback, question)
    public_errors = prompts.reading_conflicts(data["document"])
    changes = deepcopy(row)
    retained = {}
    errors = {}
    mandatory = required_changes(data["document"], feedback)
    if prepared:
        if prepared["repeat"]:
            raise ValueError("与原检查预期冲突，需重新核对验证输入")
        for key, patch in changes.items():
            if (
                key.startswith("q")
                and isinstance(patch, dict)
                and ("examples" in patch or "checks" in patch)
            ):
                errors[key] = (
                    "验证程序由平台保留，只交题目材料，不交 examples 或 checks"
                )
        for key, checks in prepared["cases"].items():
            if checks == data["document"]["questions"][int(key[1:]) - 1]["checks"]:
                continue
            if key not in targets:
                raise ValueError("实测程序超出本次审核范围")
            edit = changes.get(key)
            sample = "findings" if data["kind"] == "code_review" else "sample"
            if (
                not isinstance(edit, dict)
                or not {"body", "reference", "marks", sample} <= edit.keys()
            ):
                errors[key] = (
                    f"实测操作已更新，同步交完整 body、reference、marks、{sample}，禁止 keep 或自行写用例"
                )
                continue
            edit["examples"] = deepcopy(checks)
            examples.describe_observations(edit, checks)
        if errors:
            raise Parts(errors, {k: (k,) for k in errors})
    for key in targets:
        patch = changes.get(key)
        if not patch:
            errors[key] = "遗漏审核意见，请补交本问需改的字段或有证据的 keep"
        elif key == "first":
            if not isinstance(patch, str):
                errors[key] = "需提交完整的第一阶段材料字符串"
        elif isinstance(patch, dict) and "keep" in patch:
            keep = patch["keep"]
            if (
                key in mandatory
                or set(patch) != {"keep"}
                or not isinstance(keep, dict)
                or set(keep) != {"basis", "refs"}
                or not isinstance(keep["basis"], str)
                or not 12 <= len(keep["basis"].strip()) <= 600
                or not isinstance(keep["refs"], list)
                or not 1 <= len(keep["refs"]) <= 4
                or not all(
                    isinstance(k, str) and k in data["document"]["sources"]
                    for k in keep["refs"]
                )
            ):
                errors[key] = (
                    "请改正本问，或仅在没有平台检查冲突时用 keep 提交 12 至 600 字的具体依据和已核实的 refs"
                )
            else:
                retained[key] = changes.pop(key)["keep"]
        if (
            key in public_errors
            and (not isinstance(patch, dict) or "body" not in patch)
            and key != "first"
        ):
            errors[key] = public_errors[key] + " 请补交含完整 body 的本问变更。"
    if errors:
        raise Parts(errors, {k: (k,) for k in errors})
    # A revision sometimes fixes the whole question in prose but leaves the
    # obsolete actions implicit. Ask only for those arrays. Keep the actual
    # proposal and pass the merged result through all validators and re-runs.
    required = required_examples(data, Draft.model_validate(data["document"]), targets)
    if required:
        missing = {}
        answer = "findings" if data["kind"] == "code_review" else "sample"
        for key, reason in required.items():
            edit = changes.get(key)
            if not isinstance(edit, dict) or "examples" in edit or "checks" in edit:
                continue
            if {"body", "reference", "marks", answer} <= edit.keys():
                missing[key] = reason + " 修改后的题文已暂存，但缺少对应的新操作数组。"
            else:
                errors[key] = (
                    reason
                    + f" 同时补交完整 body、reference、marks、{answer} 和 examples。"
                )
        if errors:
            raise Parts({**errors, **missing}, {k: (k,) for k in errors | missing})
        if missing:
            raise examples.ExampleParts(missing, {k: (k, "examples") for k in missing})
    doc, variants = apply(data, files, changes, question, allow_retained=bool(retained))
    for key in targets.keys() - retained.keys() - {"first"}:
        i = int(key[1:]) - 1
        if doc["questions"][i] == data["document"]["questions"][i]:
            errors[key] = "本问没有实质变更。复核后补交实际修改的字段或有依据的 keep"
    previous = {c["key"]: c for q in data["document"]["questions"] for c in q["checks"]}
    traces = {
        c["key"]: feedback["transitions"][c["key"]]
        for q in doc["questions"]
        for c in q["checks"]
        if c["key"] in feedback.get("transitions", {}) and previous.get(c["key"]) == c
    }
    discrepancies = prompts.verified_conflicts(data, doc, files, traces)
    discrepancies.update(alignment.input_conflicts(Draft.model_validate(doc)))
    for key, issue in prompts.reading_conflicts(doc).items():
        discrepancies[key] = discrepancies.get(key, "") + issue
    for i, (old, new) in enumerate(
        zip(data["document"]["questions"], doc["questions"], strict=True), 1
    ):
        if old != new and old.get("checks") == new.get("checks"):
            gap = missing_literals(old, new)
            if gap:
                key = f"q{i}"
                discrepancies[key] = discrepancies.get(key, "") + gap
    for key, reason in discrepancies.items():
        if not question or key == f"q{question}":
            errors[key] = reason
    if errors:
        raise RevisionParts(errors, {k: (k,) for k in errors})
    response = dict(retained=retained, issues=feedback["issues"]) if retained else None
    if response and feedback.get("targets"):
        response["targets"] = {
            key: feedback["targets"][key]
            for key in retained
            if key in feedback["targets"]
        }
    return doc, variants, response


def missing_literals(old, new):
    """Prevent dropping one explicitly listed case while retaining the old checks."""

    def named(values, text):
        return {
            v
            for v in values
            if isinstance(v, str)
            and re.fullmatch(r"[\w.-]{3,64}", v)
            and any(f"{quote}{v}{quote}" in text for quote in ("'", '"', "\x60"))
        }

    inputs = [
        step["args"][0]
        for c in old["checks"]
        for step in c.get("steps", [])
        if step.get("args") and "." in step["target"]
    ]
    outputs = [item.get("value") for c in old["checks"] for item in c["expected"]]
    errors = []
    for field, title, values in (
        ("body", "题面", inputs),
        ("reference", "参考答案", outputs),
        ("sample", "试答", outputs),
    ):
        supplied = named(values, old.get(field) or "")
        if len(supplied) < 2:
            continue
        missing = sorted(v for v in supplied if v not in (new.get(field) or ""))
        if missing:
            errors.append(f"{title}遗漏了原检查的 {missing[:4]!r}。")
    if errors:
        return (
            " ".join(errors)
            + "用例未变，完整保留原有参数和结果；若只是调整归属，不要删除调用。"
        )
    return None


def _new_source_ids(extra, changes, occupied):
    """Canonicalize only unambiguous, referenced local IDs. Never change a range."""
    if not isinstance(extra, dict) or set(extra) & occupied:
        return extra
    aliases = {
        k: "r_" + k
        for k in extra
        if not k.startswith("r") and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,45}", k)
    }
    if not aliases or set(aliases.values()) & (occupied | set(extra)):
        return extra
    refs = []
    for key, patch in changes.items():
        if not isinstance(patch, dict):
            continue
        if key == "fields":
            refs.extend(f.get("refs") for f in patch.values() if isinstance(f, dict))
        if re.fullmatch(r"q[1-5]", key):
            if isinstance(patch.get("marks"), list):
                refs.extend(
                    m.get("refs") for m in patch["marks"] if isinstance(m, dict)
                )
            if isinstance(patch.get("refs"), dict):
                refs.extend(patch["refs"].values())
    refs = [
        a for a in refs if isinstance(a, list) and all(isinstance(v, str) for v in a)
    ]
    used = {v for a in refs for v in a}
    if not set(aliases) <= used or set(aliases.values()) & used:
        return extra
    for a in refs:
        a[:] = [aliases.get(v, v) for v in a]
    return {aliases.get(k, k): v for k, v in extra.items()}


def reuse_sources(draft, additions):
    """Only a *new* ID with the exact same verified excerpt can be folded.

    Keep older IDs stable for untouched marks and historical receipts. A
    different span or quotation may support a different part of an argument.
    """
    known = {}
    aliases = {}
    for key in sorted(draft.sources, key=lambda k: (k in additions, k)):
        source = draft.sources[key]
        identity = (source.path, source.start, source.end, source.quote)
        canonical = known.setdefault(identity, key)
        if canonical != key and key in additions:
            aliases[key] = canonical
    if not aliases:
        return draft
    for key in aliases:
        del draft.sources[key]
    marks = [mark for q in draft.questions for mark in q.marks]
    for entry in [*draft.fields.values(), *marks]:
        if any(key in aliases for key in entry.refs):
            entry.refs = list(dict.fromkeys(aliases.get(k, k) for k in entry.refs))
    return Draft.model_validate(draft.model_dump(mode="json"))


def apply(data, files, row, question, *, allow_retained=False):
    before = data["document"]
    doc = editable_document(data, question)
    changes = deepcopy(row)
    extra = _new_source_ids(changes.pop("sources", {}), changes, set(doc["sources"]))
    if (
        not isinstance(extra, dict)
        or set(extra) & doc["sources"].keys()
        or any(not k.startswith("r") for k in extra)
    ):
        raise ValueError("仅以新的 r 前缀编号补充证据")
    errors = {}
    for key, ref in extra.items():
        try:
            doc["sources"][key] = (
                prompts.Quote.model_validate(ref).locate(files).model_dump()
            )
        except ValueError as exc:
            errors.setdefault("sources", "补交完整的新引用表，仅写 path、start、end。")
            errors["sources"] += f" {key} {prompts.contract_error(exc)[:120]}"
    if not question:
        if "first" in changes:
            doc["first"] = changes.pop("first")
        fields = changes.pop("fields", {})
        writable = set(doc["fields"]) - {"C1", "C2", "C4", "U2", "U3"}
        if not isinstance(fields, dict) or not set(fields) <= writable:
            raise ValueError("fields 仅可提交 " + "、".join(sorted(writable)))
        doc["fields"].update(fields)
    allowed = [question] if question else range(1, len(doc["questions"]) + 1)
    if limited := (data.get("decision") or {}).get("review_scope"):
        allowed = [n for n in allowed if n in limited]
    if set(changes) - {f"q{n}" for n in allowed}:
        raise ValueError(
            "只提交允许范围内的变更。使用 q 加题号，不提交整题或 questions 数组"
        )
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
    draft = reuse_sources(draft, extra)
    result = prompts.finish(data, files, draft, data["variants"])
    if digest(before) == digest(result[0]) and not allow_retained:
        raise ValueError("没有变更，请按核实后的实际问题修订")
    return result
