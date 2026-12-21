"""No proposed Python executes in this process. Live tests require runsc."""

import json
import os
import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

from app.authoring import (
    agent,
    brief,
    compiler,
    examples,
    lab,
    native,
    observed_claims,
    probe_tool,
    verification,
)
from app.authoring.corrections import Parts
from app.authoring.jobs import Rejected
from app.authoring.skill import skill_digest
from app.exam_flow.types import digest
from app.grading import python_scenarios

FILES = {
    "events.py": """def invoke(cb, value):
    print("ignored library diagnostic")
    return cb(value)

def parse(n):
    return int(n)
"""
}


def program(code):
    return native.PythonProbe(
        key="q1_case1",
        name="observe",
        protocol=lab.PROTOCOL,
        python=native.normalize_generated(
            "import events\n" + code, protocol=lab.PROTOCOL
        ),
    )


class PolicyTests(unittest.TestCase):
    def test_versioned_program_and_receipts(self):
        raw = dict(
            key="q1_case1",
            name="observe",
            python="import events\nprint(events.parse('5'))",
            expected=[dict(value=5)],
        )
        old = native.scenario(raw)
        new = native.scenario(dict(raw, protocol="python-v2"))
        self.assertEqual(raw, old.model_dump())
        self.assertNotEqual(digest(old.model_dump()), digest(new.model_dump()))
        self.assertEqual(native.driver(old), native.DRIVER)
        self.assertEqual(native.driver(new), lab.DRIVER)
        draft = Mock()
        draft.questions = [Mock(checks=[old])]
        self.assertEqual(
            compiler.observation_driver(draft), python_scenarios.DRIVER + native.DRIVER
        )
        draft.questions[0].checks.append(new)
        self.assertEqual(
            compiler.observation_driver(draft),
            python_scenarios.DRIVER + native.DRIVER + lab.DRIVER,
        )
        with self.assertRaises(ValueError):
            native.scenario(dict(raw, protocol="unknown"))

    def test_policy(self):
        for code in (
            "import os",
            "from sys import stderr",
            "import subprocess",
            "import unknown",
            "from .events import parse",
            "from pickle import loads",
            "from operator import attrgetter",
            "open('secret')",
            "exec('a')",
            "eval('a')",
            "events.__dict__",
            "import time\ntime.sleep(2)",
            "import datetime\ndatetime.sys",
            "print(42)",
            "print(events.parse(1), 40+2)",
            "out = 42\nprint(events.parse(1), out)",
            "print((events.parse(1), 42)[1])",
            "out = [events.parse(1), 42][1]\nprint(out)",
            "out = events.parse(1) and 42\nprint(out)",
            "print({'fact': events.parse(1), 'value': 42})",
            "print(print(events.parse('4')))",
            "print=events.parse",
            "events.parse = int",
            "def handler():\n    print(events.parse(1))",
            "from collections import Counter\nCounter.__call__",
            "import json\njson.load(42)",
            "import pickle\npickle.loads(b'x')",
            "def a():\n    import os",
            "while True: pass",
        ):
            with self.subTest(code=code), self.assertRaises(ValueError):
                program(code + "\nprint(events.parse('4'))").check_modules(FILES)
        for expr in (
            "events.invoke(str, 4)",
            "events.invoke(lambda n:n+2, 4)",
            "events.invoke(print, 1)",
        ):
            program("print(" + expr + ")").check_modules(FILES)

    def test_public_callable_returns_and_typed_partial_repair(self):
        from app.authoring.corrections import PlanParts

        probe = program(
            "fn = events.invoke(lambda false: false, str)\nprint(events.invoke(lambda x: x, fn)('x'))"
        )
        self.assertIn("lambda false: false", probe.python)
        probe.check_modules(FILES)
        part = PlanParts({"run_python": "fix"})
        patch_ = {"q1": {"python": probe.python}}
        self.assertEqual(
            part.apply({"keep": 1}, patch_), {"keep": 1, "run_python": patch_}
        )
        with self.assertRaises(ValueError):
            part.apply({"keep": 1}, {"keep": 2})

    def test_missing_foreign_future_or_forged_origins_rejected(self):
        case = program("print(events.parse('2'))\nprint(events.parse('3'))")
        report = dict(
            visits=[
                dict(step=i, lines={"events.py": [5]}, arguments={}) for i in (2, 3)
            ],
            observations=[{"value": 2}, {"value": 3}],
            origins=[dict(line=i, steps=[i]) for i in (2, 3)],
        )

        def run(data):
            with patch.object(
                verification.datasette, "evaluate", return_value=deepcopy(data)
            ) as evaluate:
                actual = verification.measure_probe(
                    case, FILES, "image", "url", lambda: None
                )
                self.assertEqual(evaluate.call_args.kwargs["worker"], lab.DRIVER)
                return actual

        self.assertEqual(run(report).expected, report["observations"])
        for item in (
            None,
            [],
            [dict(line=1, steps=[1])],
            [dict(line=2, steps=[3]), dict(line=3, steps=[3])],
            [dict(line=2, steps=[2])] * 2,
        ):
            with self.subTest(item=item), self.assertRaises(verification.InvalidCheck):
                run(dict(report, origins=item))

    def test_scoped_plan_keeps_peers_and_reset_discards_old_slots(self):
        data = dict(
            kind="repository_understanding",
            conversation=[dict(role="examiner", text="只修改第 3 问，其余不变。")],
            previous_plan=dict(
                kind="repository_understanding",
                audience="新手",
                difficulty="中",
                outline=list("甲乙丙丁戊"),
                static={"2": "静态"},
            ),
        )
        self.assertEqual(brief.plan_change(data), 3)
        changed = dict(
            outline=list("ABCDE"),
            audience="专家",
            difficulty="高",
            static={"1": "改了"},
        )
        brief.preserve(data, changed, 3)
        self.assertEqual(changed["outline"], list("甲乙C丁戊"))
        self.assertEqual(changed["static"], {"2": "静态"})
        self.assertEqual(changed["audience"], "新手")
        data["conversation"].append(
            dict(role="examiner", text="其中一道考事件删除，其他要求保持不变。")
        )
        self.assertEqual(brief.plan_change(data), 0)
        data["conversation"].append(
            dict(role="examiner", text="明确替换原五问，重新开始。")
        )
        self.assertIsNone(brief.plan_change(data))
        self.assertEqual(brief.collect(data), {})


class ObservedClaimTests(unittest.TestCase):
    def setUp(self):
        self.case = dict(
            key="q1_case1",
            protocol=lab.PROTOCOL,
            python="import events\ntry:\n    events.parse('1')\nexcept ValueError as e:\n    print(str(e))\nprint(len(events.rows()))",
        )
        self.result = dict(
            key=self.case["key"],
            origins=[dict(line=6, steps=[1])],
            actual=[dict(value=1)],
        )

    def check(self, text, field="reference"):
        question = dict(body="", checks=[self.case])
        question[field] = text
        return observed_claims.conflicts(
            dict(questions=[question]), dict(checks=[self.result])
        )

    def test_direct_answer_and_exception_preconditions(self):
        self.assertIn("q1", self.check("`len(events.rows())` 为 0。"))
        self.assertIn(
            "q1", self.check("`events.parse('1')` 会抛出 ValueError。", "body")
        )
        self.assertEqual({}, self.check("`len(events.rows())` 为 1。"))
        self.assertEqual({}, self.check("如果 `len(events.rows())` 为 0。"))
        self.assertEqual({}, self.check("`len(events.rows())` 为 0.5。"))
        self.assertEqual(
            {},
            self.check("`len(events.rows())` 为 0，之后 `len(events.rows())` 为 1。"),
        )
        self.result["origins"].insert(0, dict(line=5, steps=[1]))
        self.result["actual"].insert(0, dict(value="error"))
        self.assertEqual({}, self.check("`events.parse('1')` 抛出 ValueError。"))

    def test_ambiguous_and_legacy_evidence_cannot_block(self):
        self.case["python"] += "\nprint(len(events.rows()))"
        self.result["origins"].append(dict(line=7, steps=[1]))
        self.result["actual"].append(dict(value=2))
        self.assertEqual({}, self.check("`len(events.rows())` 为 3。"))
        self.case.pop("protocol")
        self.assertEqual({}, self.check("`events.parse('1')` 抛出 ValueError。"))

    def test_named_inputs_cannot_silently_switch_state(self):
        self.case["python"] = (
            "import events\nleft=events.Store()\nright=events.Store()\n"
            "order=right.fetch('A')\nprint(order.valid)"
        )
        self.result["origins"][0]["line"] = 5
        self.assertIn("q1", self.check("创建 `order=left.fetch('A')`。", "body"))
        self.assertEqual({}, self.check("创建 `order = right.fetch('A')`。", "body"))
        self.case["python"] = self.case["python"].replace(
            "right=events.Store()", "right=left"
        )
        self.assertEqual({}, self.check("创建 `order=left.fetch('A')`。", "body"))
        self.assertEqual(
            [],
            observed_claims.completions(
                "try:\n    events.parse('1')\nexcept Exception:\n    pass",
                self.result["origins"],
            ),
        )


class ToolTests(unittest.TestCase):
    def test_outer_delimiter_and_guarded_access(self):
        row = {
            "run_python": {"q2": {"python": "import events\nprint(events.parse(5))"}}
        }
        self.assertEqual(probe_tool.parse(json.dumps(row)[:-1]), row)
        for cut in (2, 3, 4):
            with self.assertRaises(ValueError):
                probe_tool.parse(json.dumps(row)[:-cut])
        program("x=[events.parse(1)]\nprint(x[0] if x else None)").check_modules(FILES)
        for code in ("print(23 if x else None)", "print(x[0] if x else 42)"):
            with self.assertRaises(ValueError):
                program("x=[events.parse(1)]\n" + code).check_modules(FILES)

    def test_bad_envelope_does_not_pollute_next_invocation(self):
        runner = Mock(side_effect=[ValueError("bad envelope"), {"q1": []}])
        tool = probe_tool.Tool(runner)
        with self.assertRaises(ValueError):
            tool.invoke({"extra": "string"})
        tool.invoke({"run_python": {"q1": "a"}})
        runner.assert_called_with({"q1": "a"})
        with self.assertRaises(ValueError):
            examples.cases(
                {"probe_protocol": "python-v2"},
                FILES,
                1,
                {
                    "python": "import events\nprint(events.parse(5))",
                    "expected": [{"value": 5}],
                },
                designing=True,
            )

    def test_no_authority_to_set_environment_or_expected(self):
        for raw in (
            {"run_python": {}},
            {"run_python": {"q1": {"python": "x", "expected": []}}},
            {"run_python": {"q1": "x"}, "image": "mine"},
            {"run_python": []},
            {"run_python": {"q1": []}, "inspect": "true"},
        ):
            with self.assertRaises(ValueError):
                probe_tool.unwrap(raw)

    def test_no_repeat_or_peer_edits(self):
        execute = Mock(side_effect=Parts({"q2": "fix"}, {"q2": ("q2",)}))
        tool = probe_tool.Tool(execute)
        raw = {"run_python": {"q1": "a", "q2": "b"}}
        with self.assertRaises(Parts):
            tool.invoke(raw)
        for patch_ in (raw, {"q1": "replacement"}, {"q3": "outside"}, {"submit": True}):
            with self.assertRaises(ValueError):
                tool.invoke(patch_)
        self.assertEqual(execute.call_count, 1)
        execute.side_effect = None
        execute.return_value = {"q1": [], "q2": []}
        tool.invoke({"run_python": {"q2": "new"}})
        execute.assert_called_with({"q1": "a", "q2": "new"})

    def test_feedback_then_inspection_then_submit(self):
        inputs = agent.Inputs(
            dict(
                kind="repository_understanding",
                skill=skill_digest(),
                scope=dict(repository="repo", version="commit"),
            ),
            FILES,
            {},
            {},
            {},
        )
        client = agent.Agent(Mock(), Mock(), inputs)

        def trace(row):
            return dict(scope="session", session="s", result=json.dumps(row), tools=[])

        client.turn = Mock(
            side_effect=[
                trace(dict(run_python=dict(q1="a", q2="b"))),
                trace(dict(run_python=dict(q2="new"), inspect=True)),
                trace(dict(submit=True)),
            ]
        )
        result = {
            "q1": [dict(expected=[dict(value=41)])],
            "q2": [dict(expected=[dict(value=42)])],
        }
        run = Mock(
            side_effect=[
                examples.ExampleParts({"q2": "invalid"}, {"q2": ("q2",)}),
                result,
            ]
        )
        from app.authoring.prompts import header

        output, receipt = client.ask("examples", "examples", header("提案"), run)
        self.assertEqual(output, result)
        self.assertIn("q2", client.turn.call_args_list[1].args[2])
        self.assertIn("42", client.turn.call_args_list[2].args[2])
        self.assertEqual(len(receipt["sandbox_calls"]), 2)
        self.assertEqual(run.call_count, 2)
        client.turn = Mock(return_value=trace(dict(run_python=dict(q1="a", q2="b"))))
        run = Mock(
            side_effect=examples.ExampleParts(
                {"q1": "invalid", "q2": "invalid"}, {"q1": ("q1",), "q2": ("q2",)}
            )
        )
        with self.assertRaises(Rejected) as err:
            client.ask("examples", "examples", header("提案"), run)
        self.assertEqual(err.exception.code, "PROBE_INCOMPLETE")
        self.assertEqual(run.call_count, 1)


@unittest.skipUnless(
    os.getenv("VIBEEVAL_AUTHORING_RUN_LAB") == "1", "requires isolated gVisor daemon"
)
class SandboxTests(unittest.TestCase):
    def trial(self, code):
        return verification.measure_probe(
            program(code),
            FILES,
            os.environ["VIBEEVAL_AUTHORING_BASE_IMAGE"],
            os.environ["SANDBOX_DOCKER_URL"],
            lambda: None,
        )

    def test_callbacks_and_branch_outputs_are_corroborated(self):
        case = self.trial("""
from datetime import date
from operator import setitem
calls=[]
def record(n):
    calls.append(n)
    return {n}
print(events.invoke(record, 3))
print(calls)
print(events.invoke(lambda x: x, date(2020,1,2)))
try:
    events.parse("bad")
except ValueError as exc:
    print(type(exc).__name__)
print(events.parse("bad"))
print(events.parse("9"))
""")
        self.assertEqual(
            case.expected,
            [
                {"value": {"$python": "set", "items": [3]}},
                {"value": [3]},
                {"value": {"$python": "date", "iso": "2020-01-02"}},
                {"value": "ValueError"},
                {"raised": "ValueError"},
                {"value": 9},
            ],
        )
        reports = [
            verification.observations(
                [case],
                FILES,
                os.environ["VIBEEVAL_AUTHORING_BASE_IMAGE"],
                os.environ["SANDBOX_DOCKER_URL"],
            )
            for _ in range(2)
        ]
        self.assertEqual(reports[0], reports[1])
        self.assertTrue(next(verification.measured([case], reports[0]))[2])

    def test_unrelated_output_cannot_be_frozen(self):
        for code in (
            "events.parse('1')\ndata=[44]\nprint(data)",
            "calls=[]\nevents.invoke(calls.append, 4)\ncalls.append(12)\nprint(calls)",
        ):
            with self.assertRaises(verification.InvalidCheck):
                self.trial(code)
