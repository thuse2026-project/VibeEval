"""Protocol and admission checks. No candidate Python runs on the host."""

from unittest import TestCase
from unittest.mock import Mock, patch

from pydantic import TypeAdapter

from app.authoring import execution, native, prompts, verification
from app.authoring.draft import LiteralScenario
from app.grading import python_scenarios as legacy


class NativeTests(TestCase):
    files = {"inventory.py": "def price(n):\n    return n*2\n"}

    def case(self, code="from inventory import price\nprint(price(3))"):
        c = native.PythonCase(
            key="test", name="private-name", python=code, expected=[{"value": 99999}]
        )
        c.check_modules(self.files)
        return c

    def test_archive_roundtrip_and_anonymous_read(self):
        adapter = TypeAdapter(LiteralScenario)
        old = legacy.Scenario(
            key="old",
            name="legacy",
            steps=[legacy.Call(target="inventory.price", args=[3])],
            expected=[{"value": 6}],
        )
        for case in [old, self.case()]:
            raw = case.model_dump()
            self.assertEqual(adapter.validate_python(raw).model_dump(), raw)
        self.assertNotIn("python", old.model_dump())
        prompt = prompts.predict_prompt([self.case()])
        self.assertIn("price(3)", prompt)
        self.assertNotIn("99999", prompt)
        self.assertNotIn("private-name", prompt)
        with self.assertRaises(ValueError):
            adapter.validate_python({**old.model_dump(), "python": self.case().python})

    def test_excluded_operations_and_scope(self):
        for expr in [
            "open('/tmp/write')",
            "exec('x')",
            "x.__class__",
            "globals()",
            "123",
            "pickle.loads(b'unsafe')",
            "pickle.load(x)",
            "pickle.dumps(x)",
            "operator.attrgetter('key')",
            "__import__('sys')",
            "x or 42",
        ]:
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                self.case(
                    f"from inventory import price\nimport pickle, operator\nx=price(3)\nprint({expr})"
                )
        for prefix in [
            "import sys",
            "from pickle import loads",
            "import pickle as p",
            "import unknown",
            "from .inventory import price",
        ]:
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                self.case(prefix + "\nprint(price(3))")
        self.case(
            "import pickle\nfrom inventory import price\nprint(pickle.loads(pickle.dumps(price(3))))"
        )

    def test_normalize_names_not_strings_or_bound_symbols(self):
        code = "import inventory\nnull=2\nprint(inventory.price([null, true, 'false'])) # answer hint"
        fixed = native.normalize_generated(code)
        self.assertIn("[null, True, 'false']", fixed)
        self.assertNotIn("hint", fixed)

    def test_closed_lambda_inputs_to_repo_are_not_direct_probe_outputs(self):
        for expr in (
            "lambda value: int(value) * 3",
            "lambda text: int(text) if text != 'pending' else -1",
            "lambda v: v is True",
            "lambda row: 1 <= row['n'] <= 3",
        ):
            with self.subTest(expr=expr):
                self.case(f"from inventory import price\nprint(price({expr}))")
                self.case(
                    f"import inventory\nconvert = {expr}\nprint(inventory.price({{'cost': convert}}))"
                )

    def test_callback_does_not_grant_arbitrary_code_or_captured_results(self):
        for expr in (
            "lambda x: 42",
            "lambda x: result[x]",
            "lambda x: x.pop()",
            "lambda x: price(x)",
            "lambda x: (lambda y: y)(x)",
            "lambda x: x()",
            "lambda x: x.__class__",
            "lambda x: print(x)",
            "lambda x: x ** 42",
            "lambda x=1: x",
            "lambda *x: x",
            "lambda x: (y := x)",
            "lambda x: [v for v in x]",
            "lambda _x: _x",
            "lambda str: str",
        ):
            with (
                self.subTest(expr=expr),
                self.assertRaisesRegex(ValueError, "第 3 行 lambda"),
            ):
                self.case(
                    "from inventory import price\nresult = price(5)\nprint(price("
                    + expr
                    + "))"
                )
        for code in (
            "print(lambda x: x)",
            "print(sorted([2, 1], key=lambda x: x))",
            "f = lambda x: int(x)\nprint(f(1))",
            "f = lambda x: x\nf = 1\nprint(price(f))",
            "f = lambda x: x\nprint(price(1))",
        ):
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.case("from inventory import price\n" + code)

    def test_expected_never_sent_and_drift_rejected(self):
        c = self.case()
        channel = Mock()

        def reply(value):
            return dict(
                observations=[{"value": value}],
                visits=[dict(step=2, lines={"inventory.py": [2]}, arguments={})],
            )

        channel.call.side_effect = [reply(6), reply(6), reply(7)]

        def fake(files, policy, image, url, *, runner, worker):
            self.assertEqual(worker, native.DRIVER)
            self.assertEqual(policy["writable"], [])
            return runner(channel)

        with patch.object(verification.datasette, "evaluate", fake):
            report = verification.observations([c], self.files, "image", "daemon")
            self.assertFalse(report["checks"][0]["matches"])
            self.assertEqual(set(channel.call.call_args.kwargs), {"paths", "python"})
            from app.authoring import validation

            replays = {}
            execution.collect(
                [c],
                report,
                self.files,
                "image",
                "daemon",
                lambda: None,
                replays=replays,
            )
            compiled = Mock()
            compiled.draft.questions = [Mock(checks=[c])]
            _, _, second = validation.repeat_checks(
                Mock(), compiled, self.files, [{"key": c.key}], report, replays=replays
            )
            self.assertEqual(channel.call.call_count, 2)
            self.assertIsNot(second["checks"][0], report["checks"][0])
            self.assertEqual(second, report)
            with self.assertRaisesRegex(ValueError, "复测"):
                execution.collect(
                    [c], report, self.files, "image", "daemon", lambda: None
                )
            report["checks"][0]["driver"] = "different"
            with self.assertRaises(ValueError):
                list(verification.measured([c], report))

    def test_reconciliation_is_an_explicit_choice_not_implicit_agreement(self):
        case = self.case()
        predicted = {case.key: [{"value": {"a": [False]}}]}
        measured = {case.key: [{"value": {"a": [0]}}]}
        choices = prompts.output_options(case, predicted, measured)
        self.assertEqual(len(choices), 2)
        prompt = prompts.reconcile_prompt([case], predicted, measured)
        self.assertNotIn('"measured":', prompt)
        self.assertNotIn('"prediction":', prompt)

        def read(selection, verdict="已解释"):
            row = {
                "case1": dict(
                    outputs=selection,
                    verdict=verdict,
                    evidence=dict(path="inventory.py", start=1, end=2),
                    basis="第一个输出保留原数值和布尔类型差异。",
                )
            }
            return prompts.reconcile_results(
                [case], self.files, row, predictions=predicted, measured=measured
            )

        first, second = choices
        with self.assertRaises(ValueError):
            read("not-a-choice")
        with self.assertRaises(ValueError):
            prompts.check_explanation([case], read(first), measured)
        self.assertEqual(read([], "存疑")[case.key]["verdict"], "存疑")
        self.assertEqual(read(second)[case.key]["outputs"], measured[case.key])
        prompts.check_explanation([case], read(second), measured)

    def test_no_evidence_no_success(self):
        for visits in (
            None,
            [],
            [dict(step=2, lines={"unknown.py": [1]}, arguments={})],
            [dict(step=2, lines={"inventory.py": [99]}, arguments={})],
        ):
            result = {"observations": [{"value": 99999}]}
            if visits is not None:
                result["visits"] = visits
            with (
                patch.object(verification.datasette, "evaluate", return_value=result),
                self.assertRaises(verification.InvalidCheck),
            ):
                verification.observations([self.case()], self.files, "image", "daemon")
