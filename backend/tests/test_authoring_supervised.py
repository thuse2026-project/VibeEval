"""Regression tests for preflight and supervised Python observations."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.authoring import (
    brief,
    certificate,
    constraints,
    examples,
    incremental,
    lab,
    native,
    observed_claims,
    prompts,
    revisions,
    source_gate,
    verification,
)
from app.authoring.opencode import RunError

PACKAGE = {
    "store/__init__.py": "try:\n    from ._native import Map\nexcept ImportError:\n    from ._plain import Map\n",
    "store/_plain.py": """class Map:
    def __init__(self):
        self.entries = {"a": 1}

    def read(self, key):
        return self.entries[key]

    def items(self):
        return list(self.entries)
""",
}


def program(code):
    return native.PythonProbe(
        key="q1_case1",
        name="实测",
        protocol=native.CURRENT,
        python=native.normalize_generated(
            "from store._plain import Map\nx = Map()\n" + code,
            protocol=native.CURRENT,
        ),
    )


class SourceGateTests(unittest.TestCase):
    def test_hints_are_paths_only_not_source_or_authorization(self):
        selected = {"store/__init__.py": PACKAGE["store/__init__.py"]}
        inventory = {**PACKAGE, "store/_native.c": "...", "store/private.py": ""}
        self.assertEqual(source_gate.entries(selected), ["store"])
        self.assertEqual(
            source_gate.suggestions(selected, inventory), ["store/_plain.py"]
        )
        self.assertFalse(source_gate.suggestions(PACKAGE, inventory))
        self.assertEqual(set(selected), {"store/__init__.py"})
        self.assertEqual(
            source_gate.suggestions(
                {"main.py": "import plugin"}, ["plugin/__init__.py"]
            ),
            ["plugin/__init__.py"],
        )
        self.assertEqual(
            source_gate.suggestions(
                {"lib/sub/part.py": "from ..other import func"}, ["lib/other.py"]
            ),
            ["lib/other.py"],
        )
        self.assertFalse(
            source_gate.suggestions(
                {"demo.py": "from os import path"}, ["os.py", "os/path.py"]
            )
        )
        self.assertFalse(
            source_gate.suggestions({"demo.py": "not python!"}, ["demo.py"])
        )

    def test_missing_import_blocks_before_a_model_call_but_optional_dependency_does_not(
        self,
    ):
        ag = Mock()
        ag.lease.action = "plan"
        ag.inputs = SimpleNamespace(
            inventory=tuple(PACKAGE),
            checkpoint={},
            files={"store/__init__.py": PACKAGE["store/__init__.py"]},
            data={
                "kind": "auto",
                "scope": {"preflight": {"level": "supported"}},
                "probe_protocol": native.CURRENT,
            },
        )
        with (
            patch.object(examples, "sandbox_image", return_value="frozen"),
            patch.object(
                source_gate, "check_imports", return_value=[["missing", "store._plain"]]
            ) as runner,
        ):
            with self.assertRaises(RunError) as error:
                source_gate.check(ag)
            self.assertEqual(error.exception.code, "SOURCE_INCOMPLETE")
            ag.ask.assert_not_called()
            self.assertEqual(
                ag.lease.save.call_args.kwargs["source_issue"]["files"],
                ["store/_plain.py"],
            )
            self.assertNotIn("store/_plain.py", runner.call_args.args[0])
            runner.return_value = [["loaded", ""]]
            source_gate.check(ag)
            ag.inputs.data.update(kind="bug_fix")
            source_gate.check(ag)
            self.assertEqual(runner.call_count, 2)

    def test_malformed_import_reply_cannot_be_an_approval(self):
        for row in [
            True,
            [],
            [["loaded", 3]],
            [["evil", ""]],
            [["missing", "a" * 241]],
        ]:
            with (
                self.subTest(row=row),
                patch.object(source_gate.datasette, "evaluate", return_value=row),
                self.assertRaises(RunError),
            ):
                source_gate.check_imports(PACKAGE, ["store"], "image", "url")


class SupervisionTests(unittest.TestCase):
    def test_grader_warning_is_distinct_from_a_failed_contrast(self):
        target = dict(criterion="q1.m1", maximum=6, digest="bound", profile="standard")
        trials = [
            dict(
                sample="reference", answers_hash="good", total=100, scores={"q1.m1": 6}
            ),
            dict(
                sample="mistake",
                answers_hash="bad",
                total=90,
                scores={"q1.m1": 0},
                review_note="复核其他评分项",
            ),
        ]
        scores = {t["sample"]: t["scores"]["q1.m1"] for t in trials}
        self.assertTrue(certificate.target_scores_differ(scores, 6))
        self.assertEqual(certificate.contrast_outcome(trials, target), "disputed")
        trials[1].pop("review_note")
        self.assertEqual(certificate.contrast_outcome(trials, target), "distinct")
        trials[1]["scores"]["q1.m1"] = 6
        self.assertEqual(certificate.contrast_outcome(trials, target), "disputed")
        self.assertFalse(
            certificate.target_scores_differ(dict(scores, equivalent=3), 6)
        )

    def test_only_rejoin_disjoint_complete_sections(self):
        text = (
            '{"issues":[],"checked":[1],"probe":null},"coverage":{"q1":"o2 实测依据"}}'
        )
        restored = prompts.parse(text, reviewing=True)
        self.assertEqual(restored["coverage"], {"q1": "o2 实测依据"})
        self.assertEqual(restored["checked"], [1])
        self.assertIsNone(restored["probe"])
        with self.assertRaises(ValueError):
            prompts.parse(text)
        for raw in (
            text + " more",
            text.replace("coverage", "probe"),
            text[:-2],
            text.replace("coverage", "issues"),
            text.replace(',"checked":[1]', ""),
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                prompts.parse(raw, reviewing=True)

    def test_selected_question_keeps_the_rest_of_the_request(self):
        text = (
            "第 2 问保留读取场景。在写入前记录第一条数据。写入后分析可见性。其余不变。"
        )
        row = dict(role="examiner", text=text, question=2)
        result = brief.collect(dict(conversation=[row]))
        self.assertEqual(list(result), ["q2"])
        self.assertIn(text, result["q2"]["updates"])
        self.assertFalse(
            brief.collect(dict(conversation=[dict(row, role="assistant")]))
        )

    def test_comparison_is_preserved_only_for_an_explicit_existing_pair(self):
        old = "x.insert(3)\ny.replace(3)"
        obj = dict(
            document=dict(questions=[dict(checks=[dict(python=old)])]),
            decision=dict(
                question=1, text="请保留 insert 和 replace 的比较。之后再比较可见性。"
            ),
        )

        def check(code):
            return constraints.comparison_conflicts(
                obj, dict(questions=[dict(checks=[dict(python=code)])])
            )

        self.assertIn("q1", check("x.insert(9)\ny.replace(4)"))
        self.assertIn("q1", check("x.insert(3)\n# y.replace(3)"))
        self.assertFalse(check("n = 9\nx.insert(9)\ny.replace(n)"))
        obj["decision"]["text"] = "不要保留 insert 和 replace 的对比。"
        self.assertFalse(check("x.insert(9)"))
        obj["decision"]["text"] = "改为新的场景"
        self.assertFalse(check("x.insert(9)"))

    def test_old_failed_proposal_cannot_bypass_tool_or_model_checks(self):
        ag = Mock()
        ag.effort = "none"
        ag.model_for.return_value = "A"
        turn = dict(
            role="examples",
            session="s",
            scope="k",
            model="A",
            request="h",
            result='{"run_python":{"q1":{"python":"print(0)"}}}',
        )
        ag.inputs.data = dict(proposal=dict(sources={"s1": dict(path="abc.py")}))
        ag.inputs.checkpoint = dict(
            prior_failed_probes=dict(job="previous", turns=dict(examples=turn))
        )
        validate = Mock(return_value={"q1": {}})
        self.assertIsNone(examples.recover_probes(ag, ["q1"], validate))
        with patch("app.authoring.agent.require_tools") as provenance:
            ag.model_for.return_value = "B"
            self.assertIsNone(examples.recover_probes(ag, ["q1"], validate))
            ag.model_for.return_value = "A"
            self.assertIsNone(examples.recover_probes(ag, ["q1", "q2"], validate))
            validate.assert_not_called()
            validate.side_effect = ValueError("not evidence")
            self.assertIsNone(examples.recover_probes(ag, ["q1"], validate))
            provenance.assert_called_once_with([], {"abc.py"})
            validate.assert_called_once()

    def test_partial_scoring_array_does_not_replace_the_whole_table(self):
        old = [
            dict(key="a", points=4, anchor="比较", refs=["s2"]),
            dict(key="b", points=6, anchor="读取", refs=["s1"]),
        ]
        change = dict(marks=[dict(key="b", anchor="写入后读取", points=6)])
        revisions.inherit_partial_marks(old, change)
        self.assertEqual(change["marks"], [old[0], dict(old[1], anchor="写入后读取")])
        with self.assertRaises(ValueError):
            revisions.inherit_partial_marks(old, dict(marks=[dict(key="b", points=8)]))
        for edit in (dict(key="b", points=10), dict(key="c", points=3)):
            patch = dict(marks=[edit])
            revisions.inherit_partial_marks(old, patch)
            self.assertEqual(patch["marks"], [edit])

    def test_complete_ordered_outputs_are_checked_against_the_guest(self):
        case = dict(
            protocol=native.CURRENT,
            key="q1_case1",
            python="print(a)\nprint(b)\nprint(c)",
        )
        row = dict(
            key=case["key"],
            origins=[dict(line=i, steps=[i]) for i in range(1, 4)],
            actual=[
                dict(value=[["a", 2]]),
                dict(value=True),
                dict(raised="IndexError"),
            ],
        )

        def check(ref):
            return observed_claims.conflicts(
                dict(questions=[dict(body="", reference=ref, checks=[case])]),
                dict(checks=[row]),
            )

        ref = "输出依次为 `[('a',2)]`、`True`、`IndexError`。"
        self.assertFalse(check(ref))
        self.assertIn("第 1 项", check(ref.replace("[('a',2)]", "[]"))["q1"])
        self.assertIn("第 2 项", check(ref.replace("True", "1"))["q1"])
        self.assertIn("第 3 项", check(ref.replace("IndexError", "KeyError"))["q1"])
        self.assertFalse(check("如果执行另一条分支，" + ref.replace("True", "1")))
        self.assertFalse(check("输出依次为 `1`、`2`。"))
        self.assertFalse(check(ref.replace("True", "get_value()")))
        prepared = dict(
            origins={row["key"]: row["origins"]}, actual={row["key"]: row["actual"]}
        )
        self.assertEqual(
            examples.observed_lines(case, prepared)[2],
            dict(
                line=3,
                expression="print(c)",
                position=3,
                actual=dict(raised="IndexError"),
            ),
        )


class ObservationTests(unittest.TestCase):
    def test_exception_capture_and_unchanged_historical_policy(self):
        case = program("try:\n    x.read('no')\nexcept KeyError:\n    print('Oops!')")
        self.assertIn("print(type(capturedError).__name__)", case.python)
        self.assertNotIn("Oops", case.python)
        case.check_modules(PACKAGE)
        self.assertNotEqual(native.driver(case), lab.DRIVER)
        self.assertEqual(native.driver({"protocol": "python-v2"}), lab.DRIVER)
        with self.assertRaises(ValueError):
            native.normalize_generated(case.python, protocol="python-v2")
        with self.assertRaises(ValueError):
            case.check_modules({"store/__init__.py": ""})
        tested = dict(
            key=case.key,
            origins=[{"line": 6, "steps": [4]}],
            actual=[{"raised": "KeyError"}],
        )
        question = dict(
            body="",
            reference="`x.read('no')` 抛出 `TypeError`。",
            checks=[case.model_dump()],
        )
        self.assertIn(
            "q1",
            observed_claims.conflicts({"questions": [question]}, {"checks": [tested]}),
        )
        question["reference"] = "`x.read('no')` 抛出 `KeyError`。"
        self.assertFalse(
            observed_claims.conflicts({"questions": [question]}, {"checks": [tested]})
        )

    def test_public_capability_checks_cannot_be_used_for_reflection(self):
        program("print(hasattr(x,'read'))").check_modules(PACKAGE)
        for code in (
            "print(hasattr(x, '__class__'))",
            "print(hasattr(x,'_private'))",
            "f=hasattr\nprint(f(x,'read'))",
            "print(hasattr(x,'op'+'en'))",
            "print(getattr(x,'read'))",
            "print(x.__dict__)",
            "from store._plain import _secret\nprint(x.read('a'))",
            "from os import environ\nprint(x.read('a'))",
            "print('fake')",
            "print(x.read('a'), 'fake')",
            "try:\n    raise KeyError('fake')\nexcept KeyError:\n    print('fake')",
        ):
            with self.subTest(code=code), self.assertRaises(ValueError):
                program(code).check_modules(PACKAGE)

    def test_optional_peer_notes_never_replace_required_evidence(self):
        unit = {"observations": {"o1": {}}, "marks": {"m1": {}}}
        packet = {
            "questions": {
                "q1": unit,
                "q2": dict(unit, requirement={"topic": "校验指定输入"}),
            }
        }
        good = {"q2": "o1 对照指定输入的实测行为"}
        self.assertEqual(
            incremental.coverage(packet, [], dict(good, q1="o1 其他已核验的内容")), good
        )
        for x in (
            {"q1": "o1 非指定问"},
            {"q2": "o3 引用不存在的观测"},
            dict(good, q4="外部题号"),
        ):
            with self.assertRaises(ValueError):
                incremental.coverage(packet, [], x)


@unittest.skipUnless(
    os.getenv("VIBEEVAL_AUTHORING_RUN_LAB") == "1", "real runsc required"
)
class RuntimeTests(unittest.TestCase):
    image = os.getenv("VIBEEVAL_AUTHORING_BASE_IMAGE")
    url = os.getenv("SANDBOX_DOCKER_URL")

    def measure(self, code):
        return verification.measure_probe(
            program(code), PACKAGE, self.image, self.url, lambda: None
        )

    def test_incomplete_and_complete_real_imports(self):
        self.assertEqual(
            source_gate.check_imports(
                {"store/__init__.py": PACKAGE["store/__init__.py"]},
                ["store"],
                self.image,
                self.url,
            ),
            [["missing", "store._plain"]],
        )
        self.assertEqual(
            source_gate.check_imports(PACKAGE, ["store"], self.image, self.url),
            [["loaded", ""]],
        )

    def test_runtime_records_real_caught_types_including_interpreter_errors(self):
        case = self.measure("""
print(hasattr(x, 'read'))
try:
    x.read('missing')
except KeyError as exc:
    print(str(exc))
try:
    x['a'] = 2
except Exception:
    print('KeyError')
try:
    x.unknown()
except Exception as err:
    print(err)
for n in range(2):
    print(x.read('a'))
""")
        self.assertEqual(
            case.expected,
            [
                dict(value=True),
                dict(raised="KeyError"),
                dict(raised="TypeError"),
                dict(raised="AttributeError"),
                dict(value=1),
                dict(value=1),
            ],
        )
        report = verification.observations([case], PACKAGE, self.image, self.url)
        self.assertTrue(next(verification.measured([case], report))[2])
        self.assertEqual(len(report["checks"][0]["origins"]), 6)

    def test_unrelated_error_is_not_repository_evidence(self):
        with self.assertRaises(verification.InvalidCheck):
            self.measure(
                "try:\n    int('oops')\nexcept Exception as exc:\n    print(exc)"
            )
