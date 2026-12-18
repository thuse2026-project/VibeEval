"""Sanitized regressions. No provider calls or examiner data."""

import json
import unittest
from copy import deepcopy
from unittest.mock import Mock

from app.authoring import agent, prompts
from app.authoring.corrections import Parts, question_parts
from app.authoring.jobs import Rejected
from app.exam_flow.types import digest
from app.grading.python_scenarios import Scenario

FILES = {"example.py": "def size(x):\n    return len(x)\n"}
TOOLS = [
    ["skill", agent.opencode.NAME],
    ["read", "source.json"],
    ["read", "repository/example.py"],
    *[
        ["read", f".agents/skills/{agent.opencode.NAME}/{p}"]
        for p in agent.KIT_FILES[1:4]
    ],
]


def trace(row, tools=None):
    return {
        "scope": "private",
        "session": "reader",
        "tools": tools if tools is not None else TOOLS,
        "result": json.dumps(row, ensure_ascii=False),
    }


def entry(i):
    return dict(
        evidence=dict(path="example.py", start=1, end=2),
        basis="返回列表长度",
        outputs=[dict(value=i)],
    )


class ResponseTests(unittest.TestCase):
    def setUp(self):
        self.checks = [
            Scenario(
                key=f"k{i}",
                name="不应向核验者泄露",
                steps=[dict(target="example.size", args=[list(range(i))])],
                expected=[{"value": i}],
            )
            for i in range(1, 8)
        ]
        self.rows = {f"case{i}": entry(i) for i in range(1, 8)}
        self.agent = agent.Agent(
            Mock(),
            None,
            agent.Inputs(
                {"scope": {"repository": "test", "version": "unit"}}, FILES, {}, {}, {}
            ),
        )
        self.prompt = prompts.predict_prompt(self.checks)

    def ask(self, *traces):
        self.agent.turn = Mock(side_effect=traces)
        return self.agent.ask(
            "blind",
            "blind",
            self.prompt,
            lambda v: prompts.blind_results(self.checks, FILES, v),
            lambda v: {r["citation"]["path"] for r in v.values()},
        )

    def test_long_valid_evidence_is_preserved_without_rewriting_or_truncation(self):
        for longest, over in [(865, 7), (375, 4), (368, 5)]:
            rows = deepcopy(self.rows)
            for i in range(1, over + 1):
                rows[f"case{i}"]["basis"] = "核" * (longest - i) + "验"
            actual, receipt = self.ask(trace(rows))
            self.assertEqual(len(actual["k1"]["basis"]), longest)
            self.assertEqual(actual["k1"]["basis"], rows["case1"]["basis"])
            self.assertEqual(receipt["output_hash"], digest(actual))
            self.assertEqual(self.agent.turn.call_count, 1)
        self.assertIn("1600", self.prompt)
        self.assertNotIn("不应向核验者泄露", self.prompt)

    def test_only_bad_cases_replaced_and_whole_contract_checked(self):
        bad = deepcopy(self.rows)
        del bad["case2"]
        bad["case4"]["evidence"]["end"] = 3
        bad["case5"]["basis"] = "核" * 1601
        bad["case7"]["outputs"] = [{"raised": None}]
        patch = {k: self.rows[k] for k in ("case2", "case4", "case5", "case7")}
        result, receipt = self.ask(trace(bad), trace(patch, []))
        note = self.agent.turn.call_args.args[2]
        for key in patch:
            self.assertIn(key, note)
        self.assertNotIn("case1", note)
        self.assertEqual(len(result), 7)
        self.assertEqual(receipt["input_hash"], digest(self.prompt))
        self.assertEqual(receipt["tools"], TOOLS)
        self.assertEqual(result["k1"]["outputs"], [{"value": 1}])
        with self.assertRaises(Rejected):
            self.ask(trace(bad), trace(self.rows, []), trace(self.rows, []))

    def test_repairs_cannot_change_neighboring_material(self):
        old = {
            "questions": [{"title": "A", "checks": [1]}, {"title": "B", "checks": []}]
        }
        required = question_parts({2: "required"}, field="checks")
        fixed = required.apply(old, {"q2": [2]})
        self.assertEqual(fixed["questions"][0], old["questions"][0])
        self.assertEqual(fixed["questions"][1], dict(title="B", checks=[2]))
        self.assertFalse(old["questions"][1]["checks"])
        with self.assertRaises(ValueError):
            required.apply(old, {"q2": [2], "q1": [3]})
        self.assertIsInstance(required, Parts)

    def test_read_repair_requires_real_tools_and_cannot_replace_answers(self):
        missing = trace(self.rows, TOOLS[:2])
        result, _ = self.ask(missing, trace({"read_complete": True}, TOOLS[2:]))
        self.assertEqual(len(result), 7)
        with self.assertRaises(Rejected):
            self.ask(
                missing,
                trace({"read_complete": True}, []),
                trace({"read_complete": True}, []),
            )

    def test_duplicate_nonfinite_invalid_json_and_malformed_exceptions_rejected(self):
        for raw in (
            '{"a":{"same":1,"same":2}}',
            '{"x":NaN}',
            '{"x":1e500}',
            '{"x":"\\uDEAD"}',
            "{}{}",
        ):
            with self.assertRaises(ValueError):
                prompts.parse(raw)
        for invalid in (
            {"raised": 1},
            {"raised": "exception!"},
            {"value": 1, "raised": "Exception"},
            {},
        ):
            with self.assertRaisesRegex(Parts, "case2"):
                prompts.blind_results(
                    self.checks,
                    FILES,
                    {**self.rows, "case2": {**entry(2), "outputs": [invalid]}},
                )
