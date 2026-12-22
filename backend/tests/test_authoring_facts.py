"""Synthetic contract tests. Model/execution acceptance is recorded separately."""

import copy
import json
import unittest
from unittest.mock import Mock, patch

from test_authoring_compiler import FILES, example

from app.authoring import (
    agent,
    alignment,
    certificate,
    compiler,
    dialogue,
    evidence,
    facts,
    prompts,
    records,
    revisions,
    trial,
)
from app.authoring.draft import Draft
from app.authoring.opencode import MODEL, RunError
from app.exam_flow.types import digest


def material(kind="repository_understanding"):
    raw = example(kind)
    for i, q in enumerate(raw["questions"], 1):
        if kind == "code_review":
            q["findings"] = [
                dict(
                    location="maths.py",
                    trigger="输入零",
                    actual="返回一",
                    expected="返回二",
                    cause="偏移量少一",
                )
            ]
        else:
            q["sample"] = f"返回{i}。因为参数加一。"
    if kind == "repository_understanding":
        raw["questions"][1]["checks"] = [
            dict(
                key="private_case",
                name="internal_only",
                steps=[dict(target="maths.inc", args=[1])],
                expected=[{"value": 2}],
            )
        ]
    doc = Draft.model_validate(raw)
    solution = facts.solutions(
        doc,
        FILES,
        {
            qid: dict(
                answer="只有考生见过的作答片段",
                evidence={"path": "maths.py", "line": 2},
            )
            for qid in facts.numbered(doc)
        },
    )
    calls = [
        dict(key=c.key, plan=digest(c.model_dump()), actual=c.expected, matches=True)
        for q in doc.questions
        for c in q.checks
    ]
    behavior = dict(
        mode="observations",
        results=dict(status="completed", checks=calls),
        predictions={"private_case": [{"value": "must_not_hint"}]},
    )
    if doc.coding:
        groups = [dict(key=c.key, score=0, passed=False) for c in doc.tests.criteria]
        behavior = dict(
            mode="controls",
            order=["baseline", "partial", "reference"],
            results=[
                dict(
                    score=0,
                    groups=groups,
                    observations={c.key: [dict(value=i)] for c in doc.tests.criteria},
                )
                for i in range(3)
            ],
        )
    grid = facts.facts(doc, behavior, solution)
    reviews = {}
    for k, q in grid["questions"].items():
        items = [*q["reference"], *q["sample"], *q["observations"]]
        reviews[k] = dict(
            verdict="一致",
            basis="用于检验引文与程序的对应关系",
            issues={},
            marks={
                m: dict(items=items, basis="依据返回语句解释偏移") for m in q["marks"]
            },
        )
    if not doc.coding:
        reviews["probe"] = dict(
            question="q1",
            sample="s2",
            mark="m1",
            before="因为参数加一",
            equivalent="原因是加法运算使原值递增一",
            mistake="因为总是输出一",
            basis="是否说明参数改变了返回值",
        )
        if kind == "code_review":
            reviews["probe"].update(
                sample="s5",
                before="偏移量少一",
                equivalent="应再增加一",
                mistake="数据结构错误",
            )
    return doc, behavior, solution, grid, reviews


class QuestionEvidenceTest(unittest.TestCase):
    def test_assignment_review_is_anchored_in_the_current_question(self):
        doc, behavior, answers, grid, reviews = material()
        data = dict(author_receipt={})
        old = evidence.review_grid(data, doc, behavior, answers)
        self.assertEqual(old["questions"], grid["questions"])
        data["review_assignment"] = True
        new = evidence.review_grid(data, doc, behavior, answers)
        sheet = new["questions"]["q1"]
        self.assertIn("demand", facts.answer_form(new))
        self.assertIn("不能预先断言", facts.audit_prompt(new))
        answer = reviews["q1"]
        for row in [
            answer,
            dict(
                answer,
                demand="没有出现在原文里的作答要求",
                alignment="检查的原始字句必须确实来自本题题干",
            ),
        ]:
            with self.assertRaisesRegex(ValueError, "demand"):
                facts.check_question(sheet, row, False)
        review = dict(
            answer,
            demand=sheet["body"],
            alignment="要求解释输入到返回值的关系，题面没有给出该返回值",
        )
        self.assertEqual(facts.check_question(sheet, review, False), review)
        self.assertEqual(
            facts.check_question(
                sheet,
                dict(answer, issues=dict(body="题目直接给出了应由考生推演的返回值")),
                False,
            )["verdict"],
            "需修订",
        )
        with self.assertRaisesRegex(ValueError, "模板"):
            facts.check_question(old["questions"]["q1"], review, False)

    def test_relative_instructions_anchor_only_the_respective_audit_not_the_blind_solve(
        self,
    ):
        doc, behavior, answers, _, _ = material()
        topics = ["原始边界一", "原始边界二"]
        data = dict(
            goal="读懂返回值",
            author_receipt={},
            proposal=dict(id="confirmed"),
            conversation=[
                dict(
                    role="examiner",
                    text="沿用方案，只换例子",
                    proposal_id="confirmed",
                    previous_topics=topics,
                ),
                dict(role="examiner", text="第二问改成负数", question=2),
            ],
        )
        grid = evidence.review_grid(data, doc, behavior, answers)
        groups = facts.batches(grid, effort="medium")
        for i, key in enumerate(["audit", "audit2"]):
            prompt = facts.audit_prompt(groups[key])
            self.assertIn(topics[i], prompt)
            self.assertNotIn(topics[1 - i], prompt)
            self.assertNotIn(topics[i], facts.solve_prompt(doc))
            self.assertEqual("第二问改成负数" in prompt, i == 1)
        data["proposal"]["id"] = "replanned"
        new = evidence.review_grid(data, doc, behavior, answers)
        self.assertNotIn("amendment", new["questions"]["q1"])

    def test_model_meter_keeps_unknown_and_unreported_calls_out_of_confirmed_usage(
        self,
    ):
        calls = [
            dict(
                model=MODEL,
                actual=dict(
                    prompt_tokens=51, completion_tokens=2, prompt_cache_hit_tokens=10
                ),
            ),
            dict(
                model="deepseek-v4-pro",
                actual=dict(prompt_tokens=80, completion_tokens=3),
            ),
            dict(model="deepseek-v4-pro", prompt_tokens=9000, completion_tokens=8192),
            dict(
                model="private-old-alias",
                actual=dict(prompt_tokens=23, completion_tokens=4),
            ),
        ]
        rows = records.model_usage(calls)
        self.assertEqual(len(rows), 3)
        self.assertNotIn("private-old-alias", str(rows))
        totals = records.usage(calls)
        for key in totals:
            self.assertEqual(sum(row[key] for row in rows), totals[key])
        self.assertEqual(totals["output"], 9)
        self.assertEqual(totals["uncertain"], 1)
        rows = records.model_usage([calls[0], {**calls[0], "effort": "medium"}])
        self.assertEqual(len(rows), 2)
        self.assertEqual(sum(row["output"] for row in rows), 4)
        self.assertIn("medium", rows[1]["name"])
        self.assertIn("high", rows[1]["name"])

    def test_scoped_discussion_keeps_questions_and_their_actual_case_ids(self):
        doc, behavior, *_ = material()
        behavior["results"]["checks"].append({"key": "other", "actual": []})
        data = {"private_case": [1], "other": [2]}
        behavior.update(
            execution=data,
            transitions=data,
            reconciliation=data,
            repeat=behavior["results"],
        )
        evidence = dialogue.discussion_evidence({"behavior": behavior})
        evidence["question_checks"] = {
            "q2": {"basis": "kept"},
            "q1": {"basis": "other"},
        }
        packet = dict(
            document=doc.model_dump(mode="json"),
            message="只修改第二问的场景，保留其他问题和分值。",
            evidence=evidence,
        )
        original = copy.deepcopy(packet)
        result = dialogue.focus(packet)
        self.assertEqual(original, packet)
        questions = result["document"]["questions"]
        self.assertEqual(questions[1], packet["document"]["questions"][1])
        self.assertEqual(questions[0]["body"], doc.questions[0].body)
        self.assertEqual(questions[0]["total_points"], 20)
        self.assertNotIn("sample", questions[0])
        self.assertNotIn("other", prompts.json_text(result["evidence"]))
        self.assertEqual(result["evidence"]["rechecked_cases"], ["private_case"])
        for request in (
            "第 2 问这段解释有误应该怎样给分？",
            "Q2 能得几分？",
            "第二小问扣分依据是什么",
        ):
            self.assertIsNone(dialogue.explicit_target(request))
            self.assertEqual(dialogue.rubric_target(request), 2)
            self.assertEqual(
                dialogue.focus({**packet, "message": request})["document"],
                result["document"],
            )
        with self.assertRaises(ValueError):
            dialogue.validate(
                dict(answer="意见", refs=["src"], rubric={}), packet["document"]
            )
        self.assertEqual(
            result["evidence"]["behavior"]["results"]["checks"][0]["actual"],
            [{"value": 2}],
        )
        for msg in (
            "第五问和第二问哪个更难",
            "只改第二问，请对比第三问的评分标准",
            "这些例子对吗",
            "只修改第二问和第五问",
            "第1和第2问如何给分",
            "第二问和三问的评分标准",
            "第1、2问分别扣分吗",
            "第二问和其他问给分相同吗",
            "对比整题和第 2 问的分值",
            "为什么要第二问",
        ):
            wide = {**packet, "message": msg}
            self.assertIs(dialogue.focus(wide), wide)
        self.assertIsNone(dialogue.focus({**packet, "evidence": None})["evidence"])

    def test_advice_binds_the_original_topic_without_changing_focus_or_edit_rights(
        self,
    ):
        doc, *_ = material()
        topics = [f"原考点 {n}" for n in range(1, len(doc.questions) + 1)]
        packet = dict(
            document=doc.model_dump(mode="json"),
            original_outline=topics,
            message="为什么这样设计第 2 问？其他题有没有提示答案？",
            evidence=None,
        )
        before = copy.deepcopy(packet)
        reply = dialogue.advisor_packet(packet)
        self.assertEqual(before, packet)
        self.assertIsNone(dialogue.explicit_target(packet["message"]))
        for n, row in enumerate(reply["document"]["questions"], 1):
            self.assertEqual(row["number"], n)
            self.assertEqual(row["prior_topic"], topics[n - 1])
            self.assertEqual(
                row["marks"], packet["document"]["questions"][n - 1]["marks"]
            )
        narrow = dialogue.advisor_packet({**packet, "message": "第 2 问怎么给分？"})
        self.assertNotIn("marks", narrow["document"]["questions"][0])
        self.assertEqual(narrow["document"]["questions"][1]["prior_topic"], topics[1])
        for outline in (topics[:-1], None):
            unmatched = dialogue.advisor_packet({**packet, "original_outline": outline})
            for row in unmatched["document"]["questions"]:
                self.assertNotIn("prior_topic", row)

    def test_advice_separates_measured_results_from_predictions_and_private_trial_controls(
        self,
    ):
        doc, behavior, answers, grid, review = material()
        behavior["initial_expectations"] = {"private_case": ["earlier_wrong"]}
        behavior["reconciliation"] = {"private_case": {"basis": "复跑结果一致"}}
        public = dict(
            review={"verdict": "通过", "contrast": {"basis": "not_for_advice"}},
            behavior=behavior,
            verification=dict(
                questions=facts.summarize(
                    doc, grid, answers, facts.assessments(doc, grid, review)
                ),
                contrast=review["probe"],
            ),
            trials=[
                dict(
                    sample="mistake",
                    total=80,
                    scores={"q1.result": 0},
                    submission_id="private_receipt",
                )
            ],
            trial_contrast=dict(criterion="q1.result"),
            published_at=1,
        )
        original = copy.deepcopy(public)
        result = dialogue.discussion_evidence(public)
        self.assertEqual(public, original)
        self.assertEqual(result["rechecked_cases"], ["private_case"])
        self.assertEqual(
            result["behavior"]["results"]["checks"][0]["actual"], [{"value": 2}]
        )
        self.assertEqual(
            result["question_checks"]["q1"]["marks"]["result"],
            review["q1"]["marks"]["m1"]["basis"],
        )
        self.assertEqual(result["isolated_trials"][0]["points"], 0)
        for word in [
            "must_not_hint",
            "earlier_wrong",
            "not_for_advice",
            "private_receipt",
            review["probe"]["mistake"],
        ]:
            self.assertNotIn(word, prompts.json_text(result))

    def test_minimal_pairs_change_only_one_graded_answer(self):
        for kind in ("repository_understanding", "code_review"):
            doc, _, _, grid, review = material(kind)
            audit = facts.assessments(doc, grid, review)
            challenge = facts.contrast(doc, audit)
            second = compiler.profile(kind)[1][0]
            public = compiler.public(doc)[second]
            variants = [
                trial.sample_answers(doc, public, s, challenge)
                for s in certificate.TEXT_SAMPLES
            ]
            self.assertEqual(len({digest(v) for v in variants}), 5)
            for answer in variants[-2:]:
                self.assertEqual(
                    [k for k, v in answer.items() if variants[0][k] != v],
                    [challenge["answer_id"]],
                )
            if kind == "code_review":
                correct = variants[0]["findings"]["reports"][0]
                mistake = variants[-1]["findings"]["reports"][0]
                self.assertEqual(
                    [k for k, v in correct.items() if v != mistake[k]], ["cause"]
                )

    def test_trial_requires_discrimination_on_chosen_mark_not_total(self):
        trials = [
            dict(
                sample=label,
                total=score,
                answers_hash=label,
                scores={"q3.reason": points},
            )
            for label, score, points in zip(
                certificate.TEXT_SAMPLES,
                [100, 20, 0, 99, 96],
                [4, 0, 0, 4, 0],
                strict=True,
            )
        ]
        check = dict(criterion="q3.reason", maximum=4, digest="test")
        self.assertTrue(certificate.distinguished(trials, check))
        for i, change in [
            (4, dict(scores={"q3.reason": 4})),
            (3, dict(scores={"q3.reason": 1})),
            (4, dict(answers_hash="equivalent")),
            (3, dict(total=75)),
            (2, dict(total=1)),
        ]:
            rows = copy.deepcopy(trials)
            rows[i].update(change)
            self.assertFalse(certificate.distinguished(rows, check))
        self.assertFalse(certificate.distinguished(trials[:3], check))
        self.assertFalse(certificate.distinguished(trials, None))
        trials[4]["scores"]["q3.reason"] = 4
        self.assertEqual(certificate.contrast_outcome(trials, check), "disputed")
        receipt = dict(trials=trials, contrast=check)
        self.assertFalse(certificate.accepted_risk(receipt))
        receipt["risk_decision"] = dict(
            source="prior",
            proof="proof",
            examiner="reader",
            at=1,
            hash=certificate.risk_hash("prior", "proof", trials, check),
        )
        self.assertTrue(certificate.accepted_risk(receipt))
        trials[2]["total"] = 1
        self.assertFalse(certificate.accepted_risk(receipt))
        self.assertIsNone(certificate.contrast_outcome(trials, check))

    def test_public_solve_is_blind_and_auditor_does_not_receive_guesses(self):
        doc, _, answers, grid, _ = material()
        public = facts.solve_prompt(doc)
        self.assertIn(doc.first, public)
        for q in doc.questions:
            self.assertIn(q.body, public)
            for s in [
                q.reference,
                q.sample,
                q.marks[0].anchor,
                "private_case",
                "internal_only",
                "must_not_hint",
                "只有考生见过的作答片段",
            ]:
                self.assertNotIn(s, public)
        audit = facts.audit_prompt(grid)
        self.assertIn("只有考生见过的作答片段", audit)
        self.assertNotIn("must_not_hint", audit)
        self.assertEqual(facts.audit_files(grid), {"maths.py"})
        self.assertIn('"actual":{"value":2}', audit)
        answers["q1"]["evidence"]["start"] = 9
        with self.assertRaisesRegex(ValueError, "q1"):
            facts.solutions(doc, FILES, answers)

    def test_source_ids_cannot_be_confused_with_answer_or_sample_numbers(self):
        grid = material()[3]
        sheet = grid["questions"]["q2"]
        first = dict(path="sample.py", start=11, end=13)
        second = dict(path="sample.py", start=21, end=29)
        sheet["sources"].update(r1=first, s1=second)
        sheet["marks"]["m1"]["refs"] = ["s1", "r1"]
        sheet["dispute"] = dict(
            objections=["原始意见"],
            response=dict(basis="已核对实现", refs=["r1"]),
        )
        before = copy.deepcopy(grid)
        sent = facts.review_question(sheet)
        self.assertNotIn("sources", sent)
        self.assertNotIn("refs", sent["marks"]["m1"])
        self.assertEqual(sent["marks"]["m1"]["source_ranges"], [second, first])
        self.assertEqual(sent["dispute"]["response"]["source_ranges"], [first])
        self.assertEqual(sent["reference"]["r1"], sheet["reference"]["r1"])
        self.assertEqual(sent["sample"]["s1"], sheet["sample"]["s1"])
        self.assertEqual(grid, before)

    def test_source_excerpt_is_never_passed_as_the_full_review_range(self):
        doc, behavior, _, grid, _ = material()
        snapshot = doc.model_dump(mode="json")
        preview = "excerpt-only-" + "x" * 280
        ref = dict(path="maths.py", start=1, end=17, quote=preview)
        question = grid["questions"]["q2"]
        question["sources"]["src"] = ref
        question["independent"]["evidence"] = ref
        # This happens to be a repository return value, not a citation.
        question["observations"]["o1"]["actual"] = {
            "value": {"quote": "preserve-actual"}
        }
        before = copy.deepcopy(grid)
        prompt = facts.audit_prompt(grid)
        self.assertNotIn(preview, prompt)
        self.assertIn('"quote":"preserve-actual"', prompt)
        self.assertIn('"end":17,"path":"maths.py","start":1', prompt)
        self.assertEqual(before, grid)
        for key in snapshot["sources"]:
            snapshot["sources"][key] = ref
        data = dict(
            kind=doc.kind,
            scope=dict(
                repository="demo",
                version="one",
                files=list(FILES),
                writable=[],
                reference=None,
            ),
            document=snapshot,
            goal="核对表格",
            conversation=[],
            proposal=dict(sources=snapshot["sources"]),
            decision={},
        )
        previous = copy.deepcopy(data)
        final = prompts.review_prompt(data, "final", dict(behavior=behavior))
        self.assertIn('"end":17,"path":"maths.py","start":1', final)
        self.assertNotIn(preview, final)
        self.assertEqual(data, previous)

    def test_final_reviewer_must_read_the_files_behind_the_marks_too(self):
        doc, *_ = material()
        doc.sources["intro"] = next(iter(doc.sources.values())).model_copy(
            update=dict(path="README.md")
        )
        self.assertEqual(
            evidence.final_files(doc, {"refs": ["intro"]}), {"maths.py", "README.md"}
        )

    def test_typed_actuals_and_binding_of_every_claim_and_mark(self):
        doc, behavior, answers, grid, review = material()
        sealed = facts.assessments(doc, grid, review)
        self.assertEqual(facts.assessments(doc, grid, sealed), sealed)
        for remove in ["q2", "probe"]:
            with self.assertRaises(ValueError):
                facts.assessments(
                    doc, grid, {k: v for k, v in review.items() if k != remove}
                )
        for wrong in [
            [],
            ["s1", "s2", "r1"],
            ["o1", "r1", "s1"],
            ["o1", "s1", "s2", "r1", "o2"],
            ["r1", "s1", "s2", "o1", "o1"],
        ]:
            value = copy.deepcopy(review)
            value["q2"]["marks"]["m1"]["items"] = wrong
            with self.assertRaisesRegex(ValueError, "q2"):
                facts.assessments(doc, grid, value)
        review["q1"]["marks"].clear()
        with self.assertRaisesRegex(ValueError, "q1"):
            facts.assessments(doc, grid, review)
        behavior["results"]["checks"][0]["actual"] = [dict(value=True)]
        with self.assertRaises(ValueError):
            facts.facts(doc, behavior, answers)

    def test_flat_marks_use_the_exact_template_and_cannot_bypass_link_checks(self):
        doc, _, _, grid, review = material()
        form = json.loads(facts.answer_form(grid))
        self.assertEqual(set(form), set(review))
        compact = copy.deepcopy(review)
        for key, q in grid["questions"].items():
            self.assertTrue(set(q["marks"]).issubset(form[key]))
            item = compact[key]
            links = item.pop("marks")
            for number, link in links.items():
                item[number] = link["basis"]
            for ident in q["required_items"]:
                self.assertIn(ident, form[key])
                item[ident] = " ".join(
                    k for k, link in links.items() if ident in link["items"]
                )
        self.assertEqual(
            facts.assessments(doc, grid, compact), facts.assessments(doc, grid, review)
        )
        for invalid in (
            {"marks": {}},
            {"r1": "m1 m1"},
            {"s1": "m333"},
            {"o1": ""},
        ):
            with self.assertRaises(ValueError):
                facts.assessments(
                    doc, grid, {**compact, "q2": {**compact["q2"], **invalid}}
                )
        del compact["q2"]["o1"]
        with self.assertRaises(facts.AuditParts) as exc:
            facts.assessments(doc, grid, compact)
        fixed = exc.exception.apply(
            compact,
            {"q2": {"add": {"m1": {"items": ["o1"], "basis": "重新实际核对输出"}}}},
        )
        self.assertIn(
            "o1", facts.assessments(doc, grid, fixed)["q2"]["marks"]["m1"]["items"]
        )
        self.assertNotIn("marks", compact["q2"])

    def test_secondary_grading_conditions_need_their_own_support(self):
        doc, behavior, answers, _, reply = material()
        doc.questions[1].marks[
            0
        ].anchor = "算出 3.5 或说明 `x; y`。可用等价说明；必须使用原术语。"
        grid = facts.facts(doc, behavior, answers)
        sheet = grid["questions"]["q2"]
        self.assertEqual(
            sheet["conditions"],
            {
                "c1": dict(mark="m1", text="可用等价说明"),
                "c2": dict(mark="m1", text="必须使用原术语"),
            },
        )
        self.assertIn("c2", json.loads(facts.answer_form(grid))["q2"])
        with self.assertRaisesRegex(ValueError, "附加判分条件"):
            facts.assessments(doc, grid, reply)
        reply["q2"].update(
            c1="r1 源码与题面都只要求说明计算依据", c2="r99 没有这段原文不能冒充依据"
        )
        with self.assertRaisesRegex(facts.AuditParts, "c2") as fix:
            facts.assessments(doc, grid, reply)
        self.assertEqual(fix.exception.conditions, {"q2": ("c2",)})
        amended = fix.exception.apply(
            reply, {"q2": {"c2": "r1 这是已独立复核的有效关联依据"}}
        )
        self.assertEqual(
            facts.assessments(doc, grid, amended)["q2"]["conditions"]["c1"],
            reply["q2"]["c1"],
        )
        self.assertTrue(reply["q2"]["c2"].startswith("r99"))
        invalid = fix.exception.apply(
            reply, {"q2": {"c2": "r98 仍然不能证明该项的有效性"}}
        )
        with self.assertRaisesRegex(facts.AuditParts, "c2"):
            facts.assessments(doc, grid, invalid)
        rejected = copy.deepcopy(reply)
        rejected["q2"] = dict(
            verdict="需修订",
            basis="附加条件与题面允许等价表达矛盾",
            issues={"c2": "考官没有要求使用特定术语"},
        )
        blocked = facts.assessments(doc, grid, rejected)
        self.assertIn("必须使用原术语", facts.objections(grid, blocked)["q2"][0])
        doc.questions[1].marks[0].anchor = "说明偏移量。可用等价说明。"
        grid = facts.facts(doc, behavior, answers)
        del reply["q2"]["c2"]
        result = facts.assessments(doc, grid, reply)
        self.assertEqual(facts.assessments(doc, grid, result), result)
        detail = facts.summarize(doc, grid, answers, result)["q2"]["marks"]["result"][
            "conditions"
        ][0]
        self.assertEqual(detail["reference"], doc.questions[1].reference)
        self.assertEqual(detail["text"], "可用等价说明")

    def test_rejection_has_precise_targets_and_no_positive_receipt(self):
        doc, _, _, grid, review = material()
        review["q3"]["issues"] = {"r1": "与第 4 问类似，此处的解释缺少加法步骤。"}
        result = facts.assessments(doc, grid, review)
        self.assertEqual(result["q3"]["verdict"], "需修订")
        self.assertNotIn("probe", result)
        blocked = facts.objections(grid, result)
        self.assertEqual(set(blocked), {"q3"})
        self.assertIn(doc.questions[2].reference, blocked["q3"][0])
        self.assertEqual(
            revisions.review_targets(
                doc.model_dump(), {"issues": blocked["q3"], "targets": blocked}
            ),
            blocked,
        )
        review["q3"]["issues"] = {"o1": "不属于本问的实际输出"}
        with self.assertRaisesRegex(ValueError, "q3"):
            facts.assessments(doc, grid, review)

    def test_coverage_repair_adds_only_verified_missing_links_and_cannot_remove_a_veto(
        self,
    ):
        doc, _, _, grid, original = material()
        removed = copy.deepcopy(original)
        del removed["probe"]
        removed["q2"]["marks"]["m1"]["items"].remove("o1")
        with self.assertRaises(facts.AuditParts) as incomplete:
            facts.assessments(doc, grid, removed)
        patch = incomplete.exception
        self.assertEqual(patch.missing, {"q2": {"o1"}})
        self.assertTrue(patch.need_probe)
        change = {
            "q2": {
                "add": {"m1": {"items": ["o1"], "basis": "实测的第二项与加法条件一致"}}
            },
            "probe": original["probe"],
        }
        updated = patch.apply(removed, change)
        approved = facts.assessments(doc, grid, updated)
        self.assertEqual(approved["q1"], original["q1"])
        self.assertIn("o1", approved["q2"]["marks"]["m1"]["items"])
        self.assertNotIn("o1", removed["q2"]["marks"]["m1"]["items"])
        for forbidden in ["r1", "o99"]:
            bad = copy.deepcopy(change)
            bad["q2"]["add"]["m1"]["items"] = [forbidden]
            with self.assertRaises(ValueError):
                patch.apply(removed, bad)
        bad = copy.deepcopy(removed)
        bad["q1"].update(verdict="需修订", issues={"r404": "此处编号无效"})
        with self.assertRaises(facts.AuditParts) as repair:
            facts.assessments(doc, grid, bad)
        self.assertFalse(repair.exception.need_probe)
        with self.assertRaisesRegex(ValueError, "不能撤回"):
            repair.exception.apply(bad, {"q1": original["q1"], "q2": change["q2"]})
        reject = patch.apply(
            removed,
            {
                "q2": {
                    "verdict": "需修订",
                    "basis": "题干与所列实测值不一致",
                    "issues": {"o1": "需核对实测"},
                }
            },
        )
        self.assertIn(
            "q2", facts.objections(grid, facts.assessments(doc, grid, reject))
        )

    def test_contrast_is_one_anchored_edit_and_blind_to_final_reviewer(self):
        for kind in ["repository_understanding", "code_review"]:
            doc, _, _, grid, review = material(kind)
            audit = facts.assessments(doc, grid, review)
            pair, expected = facts.pair(grid, audit)
            probe = review["probe"]
            self.assertNotIn(probe["basis"], json.dumps(pair, ensure_ascii=False))
            self.assertEqual(pair["options"][expected], probe["equivalent"])
            control = facts.contrast(doc, audit)
            self.assertTrue(control["criterion"].endswith(".result"))
            self.assertNotEqual(control["mistake"], control["equivalent"])
            for change in [
                dict(before="不存在"),
                dict(mistake=probe["equivalent"]),
                dict(mark="m42"),
                dict(sample="s99"),
            ]:
                bad = {**review, "probe": {**review["probe"], **change}}
                with self.assertRaisesRegex(ValueError, "probe"):
                    facts.assessments(doc, grid, bad)

    def test_final_selection_is_blind_and_prose_repair_cannot_switch_the_vote(self):
        doc, _, _, grid, review = material()
        pair, expected = facts.pair(grid, facts.assessments(doc, grid, review))
        other = next(k for k in pair["options"] if k != expected)
        for vote in (expected, other, "无法区分"):
            row = dict(
                verdict="通过",
                fields=list(doc.fields),
                refs=list(doc.sources),
                issues=[],
                conclusion=f"evidence.pair 的 {other} 正确。",
                contrast=dict(equivalent=vote, basis=f"{expected} 说参数递增一"),
            )
            with self.assertRaises(facts.Parts) as problem:
                facts.final_review(row, doc, {}, expected)
            repair = problem.exception
            self.assertNotIn(expected, str(repair))
            self.assertNotIn(other, str(repair))
            self.assertEqual(set(repair.paths), {"conclusion", "basis"})
            fixes = dict(
                conclusion="题干输入与已核查的源码相符。", basis="返回值比传入值大一。"
            )
            with self.assertRaises(ValueError):
                repair.apply(row, dict(fixes, equivalent=expected))
            clean = repair.apply(row, fixes)
            result = facts.final_review(clean, doc, {}, expected)
            self.assertEqual(
                result["contrast"], dict(equivalent=vote, basis=fixes["basis"])
            )
            self.assertNotEqual(row["conclusion"], clean["conclusion"])
        refusal = dict(row, verdict="需核实", issues=["第 1 问尚有缺口"])
        self.assertEqual(
            facts.final_review(refusal, doc, {}, expected)["verdict"], "需核实"
        )

    def test_same_condition_under_different_keys_is_not_independent_credit(self):
        for kind in (
            "repository_understanding",
            "code_review",
            "feature_extension",
            "bug_fix",
        ):
            doc = example(kind)
            marks = doc["questions"][0]["marks"]
            marks.append(dict(marks[0], key="another_key"))
            problem = prompts.delivery_conflicts(doc)
            self.assertIn("不得重复扣分", problem["q1"])
            self.assertIn("another_key", problem["q1"])
            marks[1]["anchor"] += "另一个可独立判定的事实"
            self.assertNotIn("不得重复扣分", str(prompts.delivery_conflicts(doc)))

    def test_source_backed_dispute_binds_a_fresh_independent_ruling(self):
        doc, behavior, answers, grid, review = material()
        question = doc.questions[1]
        disputed = {"q2": ["第 2 问 r1 旧审核中对运算方向有疑问"]}
        feedback = dict(verdict="需核实", targets=disputed, issues=disputed["q2"])
        data = dict(
            document=doc.model_dump(mode="json"),
            kind=doc.kind,
            variants={},
            decision={},
        )
        patch_data = {
            "q2": {
                "keep": dict(
                    basis="参数在返回前增加一，原文符合源码中的运算顺序。",
                    refs=question.marks[0].refs,
                )
            }
        }
        retained, _, replies = revisions.reviewed_patch(
            data, FILES, patch_data, 2, feedback
        )
        self.assertEqual(retained["questions"][1], data["document"]["questions"][1])
        self.assertNotIn("dispute", grid["questions"]["q2"])
        fresh = facts.facts(doc, behavior, answers, replies)
        self.assertNotEqual(digest(fresh), digest(grid))
        self.assertEqual(
            fresh["questions"]["q2"]["dispute"]["objections"], disputed["q2"]
        )
        self.assertNotIn("dispute", fresh["questions"]["q1"])
        with self.assertRaisesRegex(ValueError, "resolution"):
            facts.assessments(doc, fresh, review)
        review["q2"][
            "resolution"
        ] = "返回值由参数加一得到。原审核将加法看作减法，不采纳。"
        audited = facts.assessments(doc, fresh, review)
        summary = facts.summarize(doc, fresh, answers, audited)
        self.assertEqual(summary["q2"]["resolution"], review["q2"]["resolution"])
        packed = records.edit_feedback(
            dict(
                review=feedback, behavior=behavior, verification=dict(questions=summary)
            )
        )
        self.assertEqual(
            packed["measured"], {"q2": grid["questions"]["q2"]["observations"]}
        )
        self.assertNotIn("must_not_hint", prompts.json_text(packed))
        with self.assertRaisesRegex(ValueError, "q2"):
            revisions.reviewed_patch(
                data,
                FILES,
                patch_data,
                2,
                {**feedback, "conflicts": {"q2": "实测不符"}},
            )

    def test_controlled_implementations_for_both_programming_types(self):
        for kind in ["bug_fix", "feature_extension"]:
            doc, _, _, grid, review = material(kind)
            proposal = facts.solve_prompt(doc)
            self.assertNotIn("-557", proposal)
            self.assertIn("public_test", proposal)
            self.assertIn("baseline", grid["controls"][0]["measured"])
            self.assertEqual(
                facts.pair(grid, facts.assessments(doc, grid, review)), (None, None)
            )

    def test_replay_requires_matching_model_scope_prompt_answer_and_tools(self):
        doc, _, answers, _, _ = material()
        inp = facts.solve_prompt(doc)
        tools = [
            ("skill", agent.opencode.NAME),
            ("read", "source.json"),
            ("read", "repository/maths.py"),
            *[
                ("read", ".agents/skills/" + agent.opencode.NAME + "/" + p)
                for p in agent.KIT_FILES[1:4]
            ],
        ]
        receipt = dict(
            session_hash="a",
            model=MODEL,
            input_hash=digest(inp),
            output_hash=digest(answers),
            tools=tools,
        )
        entry = dict(receipt=receipt, result=answers, context="original")

        def checked(item, effort=None):
            return evidence.checked_read(
                item,
                "original",
                MODEL,
                inp,
                lambda value: facts.solutions(doc, FILES, value),
                facts.solution_files,
                effort=effort,
            )

        self.assertEqual(checked(entry), answers)
        self.assertEqual(checked(entry, "none"), answers)
        with self.assertRaises(ValueError):
            checked(entry, "medium")
        thinking = {**entry, "receipt": {**receipt, "effort": "medium"}}
        with self.assertRaises(ValueError):
            checked(thinking, "none")
        self.assertEqual(checked(thinking, "medium"), answers)
        # Verification of an immutable, complete receipt uses its recorded mode.
        self.assertEqual(checked(thinking), answers)
        for update in [
            dict(effort="unknown"),
            dict(model="deepseek-v4-pro"),
            dict(input_hash="changed"),
            dict(output_hash="changed"),
            dict(tools=tools[:-1]),
            dict(session_hash=""),
        ]:
            with self.assertRaises(ValueError):
                checked({**entry, "receipt": {**receipt, **update}})
        with self.assertRaises(ValueError):
            checked({**entry, "context": "other"})
        data = dict(
            author_receipt=dict(session_hash="author"),
            preliminary=dict(receipt=dict(session_hash="pre")),
            plan_receipt=dict(session_hash="plan"),
        )
        with self.assertRaisesRegex(RunError, "REVIEW_REQUIRED"):
            evidence.separate(
                data, {}, dict(solve=entry, audit=entry), {"session_hash": "final"}
            )

    def test_explicit_boundary_cannot_pick_a_second_pass_or_an_arbitrary_suffix(self):
        label = agent.result_frame("a" * 64)
        raw = '{"fact":"ok"}'
        self.assertEqual(agent.framed_object("Done\n" + label + "\n" + raw, label), raw)
        self.assertEqual(agent.framed_object("Done." + label + "\n" + raw, label), raw)
        self.assertEqual(
            agent.framed_object("Checked a[1]." + label + "\n" + raw, label), raw
        )
        for prefix in [
            '{"first":"no"}\n',
            label + "\n",
            "not a line ",
            "[]\n",
            "VIBEVAL_RESULT_b.",
        ]:
            with self.assertRaises(ValueError):
                prompts.parse(agent.framed_object(prefix + label + "\n" + raw, label))
        with self.assertRaises(ValueError):
            prompts.parse(agent.framed_object("text\n" + raw, label))

    def test_groups_preserve_all_items_and_have_a_single_local_probe(self):
        doc, _, _, grid, reply = material()
        self.assertEqual(facts.batches(grid), {"audit": grid})
        with patch.object(facts, "GROUP_CHARS", 1):
            batches = facts.batches(grid)
        self.assertEqual(len(batches), len(grid["questions"]))
        self.assertEqual(sum(facts.wants_probe(g) for g in batches.values()), 1)
        self.assertEqual(
            {k: v for g in batches.values() for k, v in g["questions"].items()},
            grid["questions"],
        )
        target = next(g for g in batches.values() if facts.wants_probe(g))
        self.assertEqual(list(target["questions"]), ["q2"])
        with self.assertRaisesRegex(ValueError, "probe"):
            facts.assessments(doc, target, {"q2": reply["q2"], "probe": reply["probe"]})
        with self.assertRaisesRegex(ValueError, "probe"):
            facts.assessments(
                doc, batches["audit"], {"q1": reply["q1"], "probe": reply["probe"]}
            )
        for kind in ("feature_extension", "bug_fix"):
            with patch.object(facts, "GROUP_CHARS", 1):
                packets = facts.batches(material(kind)[3])
            self.assertFalse(any(facts.wants_probe(g) for g in packets.values()))

    def test_thinking_audits_have_independent_output_windows_and_receipts(self):
        for kind in (
            "repository_understanding",
            "code_review",
            "feature_extension",
            "bug_fix",
        ):
            grid = material(kind)[3]
            with self.subTest(kind=kind):
                groups = facts.batches(grid, effort="medium")
                self.assertEqual(
                    [list(g["questions"]) for g in groups.values()],
                    [[k] for k in grid["questions"]],
                )
                self.assertEqual(
                    sum(map(facts.wants_probe, groups.values())),
                    int("controls" not in grid),
                )
                proof = {
                    "solve": {},
                    "grid_hash": "hash",
                    **{
                        k: {"receipt": {"model": "deepseek-flash", "effort": "medium"}}
                        for k in groups
                    },
                }
                self.assertEqual(evidence.review_groups(grid, proof), groups)
                if len(groups) > 1:
                    proof["audit2"]["receipt"]["effort"] = "none"
                    with self.assertRaises(ValueError):
                        evidence.review_groups(grid, proof)
                    del proof["audit2"]
                    with self.assertRaises(ValueError):
                        evidence.review_groups(grid, proof)

    def test_auditors_see_scoped_examiner_directions_without_priming_the_solver(self):
        doc, behavior, answers, _, _ = material()
        data = dict(
            goal="面向基础读者",
            author_receipt={},
            conversation=[
                dict(role="agent", text="不应当成为限制的建议"),
                dict(role="examiner", text="每问最多两个输入"),
                dict(role="examiner", text="采用方案", acknowledgement=True),
            ],
        )
        with patch.object(facts, "GROUP_CHARS", 1):
            before = facts.batches(evidence.review_grid(data, doc, behavior, answers))
            data["conversation"].append(
                dict(role="examiner", text="只考负数", question=2)
            )
            after = facts.batches(evidence.review_grid(data, doc, behavior, answers))
        self.assertEqual(before["audit"], after["audit"])
        self.assertNotEqual(before["audit2"], after["audit2"])
        self.assertEqual(
            [r["text"] for r in after["audit2"]["examiner"]],
            ["面向基础读者", "每问最多两个输入", "只考负数"],
        )
        self.assertNotIn("只考负数", facts.solve_prompt(doc))
        self.assertIn("只考负数", facts.audit_prompt(after["audit2"]))
        self.assertNotIn("只考负数", facts.audit_prompt(after["audit"]))
        self.assertNotIn("不应当成为限制的建议", facts.audit_prompt(after["audit2"]))

    def test_input_preflight_preserves_literals_and_declines_ambiguous_matches(self):
        doc, *_ = material()
        question = doc.questions[1]
        step = question.checks[0].steps[0]
        step.args = [{"part": [" blue ", 1]}]
        question.body = "计算 `inc({'part':['blue', 1]})` 的结果"
        self.assertEqual(set(alignment.input_conflicts(doc)), {"q2"})
        question.body = "计算 `maths.inc({'part':[' blue ',1]})` 的结果"
        self.assertFalse(alignment.input_conflicts(doc))
        step.args = [1]
        for text in [
            "`inc(1)` 和 `inc(2)`",
            "`inc(missing)`",
            "`inc(unknown())`",
            "`other.inc(2)`",
            "`inc(n=2)`",
        ]:
            question.body = text
            self.assertFalse(alignment.input_conflicts(doc))
        question.body = "`inc(True)`"
        self.assertIn("q2", alignment.input_conflicts(doc))

    def test_repair_requires_replacing_a_duplicated_stale_test_only_on_conflict(self):
        doc, *_ = material()
        data = {"kind": doc.kind, "goal": "读源码"}
        doc.questions[2].checks = copy.deepcopy(doc.questions[1].checks)
        doc.questions[2].checks[0].key = "another"
        doc.questions[2].body = "计算 `inc(3)`"
        doc.questions[1].body = "计算 `inc(1)`"
        self.assertEqual(set(revisions.required_examples(data, doc, {"q3"})), {"q3"})
        self.assertFalse(revisions.required_examples(data, doc, {"q2"}))
        doc.questions[2].body = "计算 `inc(1)`"
        self.assertFalse(revisions.required_examples(data, doc, {"q3"}))

    def test_interrupted_review_can_only_return_complete_objections(self):
        doc, behavior, answers, _, reply = material()
        reviewer = Mock()
        reviewer.inputs.data = dict(author_receipt={}, goal="面向基础读者")
        reviewer.model_for.return_value = MODEL
        tools = [
            ("skill", agent.opencode.NAME),
            ("read", "source.json"),
            ("read", "repository/maths.py"),
            *[
                ("read", ".agents/skills/" + agent.opencode.NAME + "/" + p)
                for p in agent.KIT_FILES[1:4]
            ],
        ]
        turn = dict(
            role="audit",
            session="independent",
            model=MODEL,
            scope="source",
            result=json.dumps(reply),
            tools=tools,
        )

        def read(*attempts):
            prior = dict(
                group="audit",
                attempts=attempts,
                observations=behavior["results"],
                solve=answers,
            )
            return evidence.interrupted_objections(reviewer, doc, prior)

        self.assertEqual(read(turn), {})
        reply["q3"]["issues"] = {"r1": "此处的解释没有给出加法步骤"}
        turn["result"] = json.dumps(reply)
        self.assertEqual(set(read(turn)), {"q3"})
        self.assertEqual(read({**turn, "tools": tools[:2]}), {})
        self.assertEqual(read({**turn, "model": "other"}), {})
        self.assertEqual(read({**turn, "role": "author"}), {})
        self.assertEqual(read(turn, {**turn, "session": "other"}), {})
        self.assertEqual(read(turn, {**turn, "result": '{"q3":{}}'}), {})

        # New sessions recover only a checked negative from a broken group.
        grid = facts.facts(doc, behavior, answers)
        grid["policy"] = "material-v1"
        groups = facts.batches(grid)
        self.assertTrue(all(len(g["questions"]) <= 2 for g in groups.values()))
        key, packet = next((k, p) for k, p in groups.items() if "q2" in p["questions"])
        row = dict(
            q1={},
            q2=dict(
                verdict="需修订",
                basis="题面调用参数和用例不一致",
                issues={"calls": "两处输入实参不同，应重新对照。"},
            ),
        )
        turn.update(
            role=key, request=digest(facts.audit_prompt(packet)), result=json.dumps(row)
        )

        def recover(**changes):
            reviewer.journal = {key: {**turn, **changes}}
            return evidence.partial_objections(reviewer, doc, key, packet)

        self.assertEqual(set(recover()), {"q2"})
        row["q2"]["issues"] = {"m1": "另有判分事实与题目要求不符"}
        reviewer.journal[key + "_repair"] = {**turn, "result": json.dumps(row)}
        self.assertEqual(
            len(evidence.partial_objections(reviewer, doc, key, packet)["q2"]), 2
        )
        reviewer.journal[key + "_repair"]["session"] = "another"
        self.assertEqual(evidence.partial_objections(reviewer, doc, key, packet), {})
        author = dict(
            author_receipt={"session_hash": digest([turn["scope"], turn["session"]])},
            preliminary={"receipt": {"session_hash": "first"}},
            plan_receipt={"session_hash": "planner"},
        )
        proof = {"solve": {"receipt": {"session_hash": "solver"}}}
        with self.assertRaises(RunError):
            evidence.separate(author, behavior, proof, None, interrupted=turn)
        evidence.separate(
            author, behavior, proof, None, interrupted={**turn, "session": "other"}
        )
        self.assertEqual(recover(tools=tools[:2]), {})
        self.assertEqual(recover(request="stale"), {})
        self.assertEqual(recover(role="author"), {})
        self.assertEqual(recover(result="invalid"), {})
        row["q2"]["issues"] = {"r999": "不存在的评分依据"}
        self.assertEqual(recover(result=json.dumps(row)), {})

    def test_missing_reads_can_only_raise_bound_questions_for_a_fresh_auditor(self):
        doc, behavior, answers, grid, reply = material()
        reviewer = Mock()
        reviewer.effort = "medium"
        reviewer.model_for.return_value = MODEL
        groups = facts.batches(grid, effort="medium")
        item = groups["audit3"]
        issue = {"r1": "加法步骤是否与题目所给输入一致？"}
        row = {"q3": {**reply["q3"], "issues": issue}}
        turn = dict(
            role="audit3",
            session="reader",
            scope="files",
            tools=[],
            model=MODEL,
            effort="medium",
            request=digest(facts.audit_prompt(item)),
            result=json.dumps(row),
        )

        def recover(*attempts):
            return evidence.pending_questions(
                reviewer,
                doc,
                grid,
                dict(
                    group="audit3",
                    attempts=attempts,
                    observations=behavior["results"],
                    solve=answers,
                ),
            )

        pending = recover(turn)
        self.assertEqual(pending, {"q3": issue})
        self.assertEqual(
            recover({**turn, "result": json.dumps({"q3": reply["q3"]})}), {}
        )
        for change in (
            dict(role="author"),
            dict(model="other"),
            dict(request="wrong"),
            dict(effort="none"),
            dict(result="{}"),
        ):
            self.assertEqual(recover({**turn, **change}), {})
        self.assertEqual(recover(turn, {**turn, "scope": "different"}), {})
        for invalid in (
            {"q3": {}},
            {"q3": {"missing": "不属于原题"}},
            {"q3": {"r1": ""}},
        ):
            with self.assertRaises(ValueError):
                evidence.with_pending(grid, invalid)
        fresh = evidence.with_pending(grid, pending)
        changed = facts.batches(fresh, effort="medium")
        self.assertEqual(
            [
                k
                for k in groups
                if facts.audit_prompt(groups[k]) != facts.audit_prompt(changed[k])
            ],
            ["audit3"],
        )
        self.assertIn("check_again", facts.audit_prompt(changed["audit3"]))
        with self.assertRaisesRegex(ValueError, "recheck"):
            facts.assessments(doc, fresh, reply)
        reply["q3"]["recheck"] = {"r2": "重新核对本题输入和原函数得到了相同的结果。"}
        with self.assertRaisesRegex(ValueError, "recheck"):
            facts.assessments(doc, fresh, reply)
        reply["q3"]["recheck"] = {"r1": "重新核对本题输入和原函数得到了相同的结果。"}
        with self.assertRaisesRegex(ValueError, "recheck"):
            facts.assessments(doc, grid, reply)
        result = facts.assessments(doc, fresh, reply)
        summary = facts.summarize(doc, fresh, answers, result)
        self.assertEqual(
            summary["q3"]["rechecks"],
            [{"question": issue["r1"], "answer": reply["q3"]["recheck"]["r1"]}],
        )
        rejected = facts.assessments(doc, changed["audit3"], row)
        self.assertEqual(rejected["q3"]["verdict"], "需修订")

    def test_reuse_only_successful_groups_with_unchanged_inputs(self):
        doc, _, _, grid, reply = material()
        member = Mock(journal={}, source="fixed")
        member.inputs.data = {"skill": "kit"}
        member.model_for.return_value = MODEL

        def validate(v):
            return facts.assessments(doc, grid, v)

        tools = [
            ("skill", agent.opencode.NAME),
            ("read", "source.json"),
            ("read", "repository/maths.py"),
            *[
                ("read", ".agents/skills/" + agent.opencode.NAME + "/" + p)
                for p in agent.KIT_FILES[1:4]
            ],
        ]
        ask = member.ask

        def entry(row):
            result = validate(row)
            return dict(
                context=evidence.context_hash("fixed", "kit"),
                result=result,
                receipt=dict(
                    session_hash="prior",
                    tools=tools,
                    model=MODEL,
                    input_hash=digest("same"),
                    output_hash=digest(result),
                ),
            )

        def read(prior):
            member.inputs.checkpoint = {
                "prior_evidence": {"job": "old", "audit2": prior}
            }
            item = entry(reply)
            ask.return_value = item["result"], item["receipt"]
            return evidence.read(
                member,
                "audit2",
                "same",
                validate,
                lambda value: facts.audit_files(grid),
            )

        self.assertEqual(read(entry(reply))["reused_from"], "old")
        ask.assert_not_called()
        bad = copy.deepcopy(reply)
        bad["q3"]["issues"] = {"s1": "此处有问题须重新复核"}
        self.assertNotIn("reused_from", read(entry(bad)))
        self.assertEqual(ask.call_count, 1)
        self.assertNotIn("reused_from", read({**entry(reply), "context": "other"}))
        self.assertEqual(ask.call_count, 2)
