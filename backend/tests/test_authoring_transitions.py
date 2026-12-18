"""Synthetic string calls. Test the isolated worker and its host-side bounds."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.authoring import prompts, transitions
from app.grading.python_scenarios import Scenario


class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.files = {
            "shop.py": (
                "def label(word):\n"
                "    private_local = 'do not collect'\n"
                "    word = word.replace('-', '_')\n"
                "    word = word.replace('.', '_')\n"
                "    return word.lower()\n"
            )
        }
        self.observed = [{"value": "big_sale"}]
        self.case = Scenario(
            key="label",
            name="商品标签",
            steps=[dict(target="shop.label", args=["BIG-Sale"])],
            expected=self.observed,
        )
        self.raw = dict(
            plain={"observations": self.observed},
            changes=[[1, "word", [[3, "BIG_Sale"]], 5, "big_sale", None]],
        )

    def check(self, raw):
        return transitions.checked(raw, self.case, self.files, self.observed)

    def isolated_result(self):
        # Only this hard-coded synthetic fixture runs in the test subprocess.
        with tempfile.TemporaryDirectory() as temp:
            Path(temp, "shop.py").write_text(self.files["shop.py"], encoding="utf8")
            request = dict(id="1", op="observe", steps=self.case.model_dump()["steps"])
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    transitions.DRIVER.replace('"/workspace"', json.dumps(temp)),
                ],
                input=json.dumps(request) + "\n",
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
        self.assertNotIn("private_local", result.stdout)
        self.assertNotIn("do not collect", result.stdout)
        return json.loads(result.stdout)["value"]

    def test_returned_pair_locates_source_and_current_order_after_insert(self):
        self.files["shop.py"] = (
            "TABLE = [\n"
            "    ('large', 'new'),\n"
            "    ('BIG', 'big_sale'),\n"
            "]\n"
            "TABLE.insert(0, ('small', 'old'))\n"
            "def label(word):\n"
            "    for prefix, replacement in TABLE:\n"
            "        if word.startswith(prefix):\n"
            "            return replacement\n"
            "    return word\n"
        )
        result = self.check(self.isolated_result())[0]
        self.assertEqual(result["returned"], "big_sale")
        self.assertEqual(
            result["table_entry"],
            {"line": 3, "source": "('BIG', 'big_sale'),", "position": 3, "total": 3},
        )
        self.files["shop.py"] = self.files["shop.py"].replace(
            "('small', 'old')", "('BIG', 'big_sale')"
        )
        self.assertNotIn("table_entry", self.check(self.isolated_result())[0])

    def test_fixed_worker_records_only_mutations_of_the_supplied_parameter(self):
        self.assertEqual(self.isolated_result(), self.raw)
        with patch.object(
            transitions.datasette, "evaluate", return_value=self.raw
        ) as run:
            traces = transitions.collect(
                [self.case],
                {"label": self.observed},
                self.files,
                "sha256:" + "f" * 64,
                "isolated",
                lambda: None,
            )
        self.assertEqual(run.call_args.kwargs["worker"], transitions.DRIVER)
        self.assertEqual(traces["label"][0]["after_line"], [[3, "BIG_Sale"]])
        self.assertEqual(
            traces["label"][0]["changed_by"], {"3": "word = word.replace('-', '_')"}
        )
        self.assertEqual(traces["label"][0]["return_line"], 5)
        prompt = prompts.reconcile_prompt(
            [self.case],
            {"label": [dict(value="wrong")]},
            {"label": self.observed},
            traces=traces,
        )
        self.assertIn("BIG_Sale", prompt)
        self.assertNotIn("private_local", prompt)
        self.assertNotIn("word.replace('.', '_')", prompt)
        self.assertIn("word.replace('-', '_')", prompt)
        blind = prompts.predict_prompt([self.case])
        self.assertNotIn("word.replace", blind)
        self.assertNotIn("BIG_Sale", blind)
        self.assertNotIn("big_sale", blind)
        self.assertNotIn("transitions", blind)

    def test_mismatched_or_unbounded_diagnostics_are_never_evidence(self):
        self.assertEqual(
            self.check({**self.raw, "plain": {"observations": [{"value": "wrong"}]}}),
            [],
        )
        for bad in (
            [1, "wrong", [[3, "ABC"]], 5],
            [1, "word", [[3, "X" * 97]], 5],
            [1, "word", [[3, "A\nB"]], 5],
            [1, "word", [[99, "ABC"]], 5],
            [1, "word", [], 1],
            [True, "word", [], 5],
            [2, "word", [], 5],
        ):
            with self.subTest(bad=bad):
                self.assertEqual(
                    self.check(dict(self.raw, changes=[bad + ["big_sale", None]])), []
                )
        self.assertFalse(
            self.check(dict(self.raw, changes=[[1, "word", [], 5, "other", None]]))
        )
        self.assertEqual(
            self.check(dict(self.raw, changes=self.raw["changes"] * 2)), []
        )
        self.assertEqual(self.check({"status": "infrastructure_failed"}), [])

    def test_direct_stdlib_substitutions_include_only_bound_parameter_calls(self):
        self.files["shop.py"] = (
            "import re\n"
            "def label(word):\n"
            "    private_local = re.sub('private_local', 'unused', 'unrelated')\n"
            "    word = re.sub(r'\\.', '_', word)\n"
            "    word = re.sub('-', '_', word)\n"
            "    stem = 'big'\n"
            "    rule = r'(?i)(' + stem[0] + ')' + stem[1:] + '_sale$'\n"
            "    word = word.lower()\n"
            "    return re.sub(rule, r'\\1ig_sale', word)\n"
        )
        raw = self.isolated_result()
        trace = self.check(raw)[0]
        self.assertEqual(trace["after_line"], [[5, "BIG_Sale"], [8, "big_sale"]])
        self.assertEqual(
            trace["substitutions"],
            [
                dict(line=4, pattern=r"\.", replacement="_", changed=False),
                dict(line=5, pattern="-", replacement="_", changed=True),
                dict(
                    line=9,
                    pattern="(?i)(b)ig_sale$",
                    replacement=r"\1ig_sale",
                    changed=False,
                ),
            ],
        )
        corrupted = raw["changes"][0][-1]
        corrupted[1][-1] = "not the runtime output"
        self.assertNotIn(5, [r["line"] for r in self.check(raw)[0]["substitutions"]])
        corrupted.append(list(corrupted[0]))
        self.assertNotIn("substitutions", self.check(raw)[0])
