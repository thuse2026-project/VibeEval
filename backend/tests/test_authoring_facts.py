"""Synthetic contract tests. Model/execution acceptance is recorded separately."""

import copy
import json
import unittest

from test_authoring_compiler import FILES, example

from app.authoring import (
    agent,
    certificate,
    compiler,
    evidence,
    facts,
    prompts,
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

        def checked(item):
            return evidence.checked_read(
                item,
                "original",
                MODEL,
                inp,
                lambda value: facts.solutions(doc, FILES, value),
                facts.solution_files,
            )

        self.assertEqual(checked(entry), answers)
        for update in [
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
        for prefix in ['{"first":"no"}\n', label + "\n", "not a line "]:
            with self.assertRaises(ValueError):
                prompts.parse(agent.framed_object(prefix + label + "\n" + raw, label))
        with self.assertRaises(ValueError):
            prompts.parse(agent.framed_object("text\n" + raw, label))
