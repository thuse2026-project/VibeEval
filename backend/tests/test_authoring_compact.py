"""Synthetic contracts, separate from sandbox and live grader acceptance."""

from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from test_authoring_facts import material

from app.authoring import (
    certificate,
    compact,
    dialogue,
    examples,
    native,
    records,
    revisions,
    trial,
    verification,
)
from app.authoring.opencode import RunError
from app.exam_flow.types import digest
from app.grading.four_worker import blank_suggestion


class ReviewTests(TestCase):
    def setUp(self):
        self.doc, self.behavior, _, self.grid, _ = material()
        self.review = dict(
            verdict="通过",
            checked=[1, 2, 3, 4, 5],
            issues=[],
            probe=dict(
                question="q1",
                mark="m1",
                before="返回1",
                equivalent="结果为一",
                mistake="返回2",
                basis="结果发生改变，应当在本项扣分。",
            ),
        )

    def test_missing_or_duplicate_question_never_passes(self):
        for values in ([1, 2, 3, 4], [1, 1, 2, 3, 4, 5], [1, 2, 3, 4, True]):
            with self.assertRaises(ValueError):
                compact.parse(self.doc, {**self.review, "checked": values})

    def test_exact_span_and_replay(self):
        result = compact.parse(self.doc, self.review)
        self.assertEqual(result, compact.parse(self.doc, result))
        variant = compact.probe_for(self.doc, result["probe"])
        self.assertEqual(
            variant["mistake"], self.doc.questions[0].sample.replace("返回1", "返回2")
        )
        for field, value in [
            ("before", "臆造片段"),
            ("mark", "m90"),
            ("mistake", "返回1"),
        ]:
            with self.assertRaises(ValueError):
                compact.parse(
                    self.doc,
                    {**self.review, "probe": {**self.review["probe"], field: value}},
                )

    def test_review_report_edits_one_field_only(self):
        doc, *_ = material("code_review")
        probe = {
            **self.review["probe"],
            "before": "返回一",
            "equivalent": "结果为一",
            "mistake": "返回三",
        }
        result = compact.parse(doc, dict(self.review, checked=[1], probe=probe))
        actual = compact.probe_for(doc, result["probe"])
        self.assertEqual(actual["answer_id"], "findings")
        self.assertEqual(
            actual["mistake"][0],
            {**doc.questions[0].findings[0].model_dump(), "actual": "返回三"},
        )

    def test_only_material_errors_create_repair_targets(self):
        issue = dict(
            severity="risk",
            category="grading",
            question=3,
            description="易产生分歧",
            evidence="两种措辞均可接受",
            suggestion="考官复核",
        )
        row = dict(self.review, issues=[issue])
        table, review = compact.present(self.grid, compact.parse(self.doc, row))
        self.assertEqual(table["profile"], "expanded")
        self.assertTrue(review["warnings"])
        self.assertFalse(review["targets"])
        discussion = dialogue.discussion_evidence(
            dict(verification=table, review=review)
        )
        self.assertIn("q3", discussion["question_checks"])
        self.assertNotIn("mistake", str(discussion))
        issue["severity"] = "major"
        with self.assertRaises(ValueError):
            compact.parse(self.doc, row)
        row.update(verdict="需核实", probe=None)
        _, review = compact.present(self.grid, compact.parse(self.doc, row))
        self.assertEqual(set(review["targets"]), {"q3"})
        issue["severity"] = "decision"
        row["verdict"] = "需考官决定"
        self.assertEqual(compact.parse(self.doc, row)["verdict"], "需考官决定")

    def test_independence_and_legacy_plan(self):
        data = dict(
            kind="repository_understanding",
            review_policy="material-v1",
            proposal={},
            plan_receipt=dict(session_hash="p"),
            author_receipt=dict(session_hash="w"),
            preliminary=dict(method="platform", receipt=None),
            preparation=dict(receipt=dict(session_hash="e")),
        )
        self.assertFalse(compact.enabled(data))
        data["proposal"]["outline"] = list("甲乙丙丁戊")
        self.assertTrue(compact.enabled(data))
        for value in ["p", "w", "e", ""]:
            with self.assertRaises(RunError):
                compact.independent(data, dict(session_hash=value))
        compact.independent(data, dict(session_hash="new"))
        self.assertFalse(compact.enabled(dict(data, kind="bug_fix")))

    def test_proportions_never_override_a_requested_allocation(self):
        data = dict(goal="考查行为", conversation=[], review_policy="material-v1")
        marks = [dict(points=4), dict(points=4), dict(points=3)]
        constrained = deepcopy(marks)
        revisions.allocate_marks(dict(data, goal="最高权重 10 分"), 1, constrained, 10)
        self.assertEqual(marks, constrained)
        revisions.allocate_marks(data, 1, marks, 10)
        self.assertEqual(sum(m["points"] for m in marks), 10)
        self.assertTrue(all(m["points"] > 0 for m in marks))

    def test_unmeasured_program_is_not_a_deliverable_case(self):
        files = {"inventory.py": "def price(n):\n    return n*2\n"}
        raw = dict(python="from inventory import price\nprint(price(3))")
        data = dict(kind="repository_understanding", decision={}, conversation=[])
        probe = examples.cases(data, files, 1, raw, designing=True)[0]
        self.assertIs(type(probe), native.PythonProbe)
        with self.assertRaises(ValueError):
            native.scenario(probe.model_dump())
        with self.assertRaises(ValueError):
            examples.cases(data, files, 1, raw)
        observed = dict(
            observations=[dict(value=6)],
            origins=[dict(line=2, steps=[2])],
            visits=[dict(step=2, lines={"inventory.py": [2]}, arguments={})],
        )
        with patch.object(
            verification.datasette, "evaluate", return_value=deepcopy(observed)
        ):
            case = verification.measure_probe(probe, files, "img", "url", lambda: None)
        self.assertEqual(case.expected, [dict(value=6)])
        self.assertNotIn("expected", probe.model_dump())
        index = compact.execution_index(
            files, dict(results=dict(checks=[dict(observed, key="price")]))
        )
        self.assertEqual(index, {"price": {"2": ["inventory.py:1 price"]}})
        with (
            patch.object(
                verification.datasette,
                "evaluate",
                return_value={"observations": [dict(value=6)]},
            ),
            self.assertRaises(ValueError),
        ):
            verification.measure_probe(probe, files, "img", "url", lambda: None)


class TrialTests(TestCase):
    def setUp(self):
        self.probe = dict(profile="standard", maximum=4, criterion="q1.m1")
        self.check = certificate.target(self.probe)
        self.trials = [
            dict(sample=k, answers_hash=k, total=96 + v, scores={"q1.m1": v})
            for k, v in (("reference", 4), ("mistake", 0))
        ]

    def test_pair_cannot_replace_extended_or_legacy_receipts(self):
        self.assertEqual(
            certificate.contrast_outcome(self.trials, self.check), "distinct"
        )
        for profile in ["expanded", None]:
            other = certificate.target(dict(self.probe, profile=profile))
            self.assertIsNone(certificate.contrast_outcome(self.trials, other))
        self.trials[1]["scores"]["q1.m1"] = 4
        self.trials[1]["total"] = 100
        self.assertEqual(
            certificate.contrast_outcome(self.trials, self.check), "disputed"
        )
        self.trials[1]["answers_hash"] = self.trials[0]["answers_hash"]
        self.assertIsNone(certificate.contrast_outcome(self.trials, self.check))

    def test_aggregate_drift_is_not_a_target_dispute(self):
        receipt = dict(
            protocol=certificate.PAIR, contrast=self.check, trials=self.trials
        )
        self.assertIsNone(certificate.score_warning(receipt))
        self.trials[0]["total"] = 95
        self.trials[0]["scores"]["q2.m1"] = 0
        self.trials[1]["scores"]["q2.m1"] = 5
        self.assertIn("另有 1 个", certificate.score_warning(receipt))
        self.trials[0]["total"] = 96
        self.assertTrue(certificate.score_warning(receipt))
        self.assertIsNone(
            certificate.score_warning(dict(receipt, trials=self.trials[:1]))
        )
        self.trials[0]["scores"]["q1.m1"] = 0
        self.assertIsNone(certificate.score_warning(receipt))

    def test_never_accept_an_incomplete_or_invalid_trial_as_a_risk(self):
        for trials in [
            [],
            self.trials[:1],
            self.trials[::-1],
            [dict(self.trials[0], total=79), self.trials[1]],
        ]:
            self.assertIsNone(certificate.contrast_outcome(trials, self.check))

    def test_a_complete_but_flagged_grade_always_requires_a_risk_decision(self):
        result = dict(
            status="needs_review",
            suggestion=dict(review_note="答案内部矛盾", marks=[dict(score=2)]),
        )
        self.assertIsNone(trial.reviewable_note(result, None))
        note = trial.reviewable_note(result, self.probe)
        self.assertEqual(note, "答案内部矛盾")
        self.trials[1]["review_note"] = note
        self.assertEqual(
            certificate.contrast_outcome(self.trials, self.check), "disputed"
        )
        result["suggestion"]["marks"][0]["score"] = None
        self.assertIsNone(trial.reviewable_note(result, self.probe))

    def test_empty_form_requires_full_keys_and_no_meaningful_answers(self):
        rules = [dict(key="m", answer_id="q", maximum=5)]
        self.assertEqual(blank_suggestion(rules, dict(q=" "))["marks"][0]["score"], 0)
        for answers in [{}, {"q": "内容"}, {"q": {"reports": []}}, {"q": "", "x": ""}]:
            self.assertIsNone(blank_suggestion(rules, answers))

    def test_preview_reuse_bound_to_result_and_current_proof(self):
        db = Mock()
        draft = SimpleNamespace(task_id="t", item_key="k", revision=3, digest="d")
        value = dict(proof="x", receipt=dict(trials=self.trials))
        prior = SimpleNamespace(
            checkpoint=dict(
                trial_result=value, proof_hash="x", preview_hash=digest(value)
            )
        )
        db.scalar.return_value = prior
        proof = SimpleNamespace(evidence_hash="x")
        self.assertIs(records.completed_trial(db, draft, proof), prior)
        self.assertIsNone(
            records.completed_trial(db, draft, SimpleNamespace(evidence_hash="y"))
        )
        self.trials[1]["total"] = 75
        self.assertIsNone(records.completed_trial(db, draft, proof))
