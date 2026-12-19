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

    def test_expected_never_sent_and_drift_rejected(self):
        c = self.case()
        channel = Mock()

        def reply(value):
            return dict(
                observations=[{"value": value}],
                visits=[dict(step=2, lines={"inventory.py": [2]}, arguments={})],
            )

        channel.call.side_effect = [reply(6), reply(7)]

        def fake(files, policy, image, url, *, runner, worker):
            self.assertEqual(worker, native.DRIVER)
            self.assertEqual(policy["writable"], [])
            return runner(channel)

        with patch.object(verification.datasette, "evaluate", fake):
            report = verification.observations([c], self.files, "image", "daemon")
            self.assertFalse(report["checks"][0]["matches"])
            self.assertEqual(set(channel.call.call_args.kwargs), {"paths", "python"})
            with self.assertRaisesRegex(ValueError, "复测"):
                execution.collect(
                    [c], report, self.files, "image", "daemon", lambda: None
                )
            report["checks"][0]["driver"] = "different"
            with self.assertRaises(ValueError):
                list(verification.measured([c], report))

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
