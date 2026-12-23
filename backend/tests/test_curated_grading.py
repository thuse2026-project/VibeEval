"""Exercise only checked-in trusted fixtures. Live submissions require runsc."""

import json
import runpy
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from app.authoring.images import specification
from app.grading import curated, objective
from examples.curated_bank import ROOT, release_inputs, scoring_materials

IMAGE = "sha256:" + "a" * 64
MAINTAINER = ROOT / "maintainer"


def trusted_responses(key, rule, reference):
    # No submission path or external archive is accepted here.
    requests = [
        {"id": p["method"] + str(i), "op": "observe", "reset": i == 0, **call}
        for group in rule["criteria"]
        for p in group["probes"]
        for i, call in enumerate(p["calls"])
    ]
    with TemporaryDirectory() as temp:
        root = Path(temp)
        if key.startswith("booking-"):
            original = ROOT / "problems/python-debug-01/src/booking.py"
            module = root / "booking.py"
            if reference and key == "booking-window":
                (root / "base_booking.py").write_bytes(original.read_bytes())
                window = (MAINTAINER / "booking-r2/window_reference.py").read_text(
                    encoding="utf-8"
                )
                module.write_text(
                    window.replace("from booking import", "from base_booking import"),
                    encoding="utf-8",
                )
            else:
                source = (
                    MAINTAINER / "python-debug-01/reference/booking.py"
                    if reference
                    else original
                )
                module.write_bytes(source.read_bytes())
        else:
            source = (
                MAINTAINER / "campus-r2" / key / "reference"
                if reference
                else ROOT / "problems/campus-r2" / key / "src"
            )
            for path in source.glob("*.py"):
                (root / path.name).write_bytes(path.read_bytes())
        program = curated.WORKER.replace('"/workspace/src"', repr(str(root)))
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", program],
            cwd=root,
            input="".join(json.dumps(r) + "\n" for r in requests),
            text=True,
            capture_output=True,
            check=True,
            timeout=15,
        )
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    if [row["id"] for row in rows] != [r["id"] for r in requests]:
        raise ValueError("incomplete observation sequence")
    return [row["value"] for row in rows]


class CuratedGradingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = {
            item.catalogue["question_id"]: item
            for item in release_inputs()
            if item.objective
        }

    def test_original_fixtures_and_all_groups(self):
        failures = runpy.run_path(str(MAINTAINER / "campus-r2/verify.py"))["FAILURES"]
        failures["booking-repair"] = {"adjacent", "cancel", "reverse", "mixed"}
        self.assertEqual(len(self.items), 18)
        for key, item in self.items.items():
            marking, rule = scoring_materials(item, IMAGE)
            spec = specification(IMAGE, item.files, item.writable)
            stage = {
                **item.materials.stage(item.catalogue, spec).model_dump(mode="json"),
                "public_test_profile": curated.PROFILE,
            }
            self.assertTrue(
                objective.matches_archived_rule(
                    rule,
                    marking.objective_sha256,
                    stage=stage,
                    spec=spec.model_dump(mode="json"),
                )
            )
            for reference in (False, True):
                with self.subTest(question=key, reference=reference):
                    channel = Mock()
                    channel.call.side_effect = trusted_responses(key, rule, reference)
                    result = curated.compare(channel, rule)
                    expected = (
                        set()
                        if reference
                        else failures.get(key, {g["key"] for g in rule["criteria"]})
                    )
                    self.assertEqual(
                        {g["key"] for g in result["groups"] if not g["passed"]},
                        expected,
                    )
                    self.assertEqual(result["score"], 70 - 10 * len(expected))
                    self.assertTrue(
                        all(
                            set(call.kwargs) == {"reset", "setup", "expression"}
                            for call in channel.call.call_args_list
                        )
                    )

    def test_group_is_indivisible_and_guest_cannot_supply_score(self):
        _, rule = scoring_materials(self.items["booking-repair"], IMAGE)
        probes = [p for g in rule["criteria"] for p in g["probes"]]
        good = trusted_responses("booking-repair", rule, True)
        pos = 0
        for p in probes:
            start = pos
            pos += len(p["calls"])
            if (
                p
                not in next(g for g in rule["criteria"] if g["key"] == "existing")[
                    "probes"
                ]
            ):
                continue
            replies = good.copy()
            replies[start] = {"failed": True}
            channel = Mock()
            channel.call.side_effect = replies
            self.assertEqual(curated.compare(channel, rule)["score"], 60)
        channel = Mock()
        channel.call.return_value = {"score": 70, "passed": True}
        with self.assertRaises(ValueError):
            curated.compare(channel, rule)

    def test_rule_tampering_or_image_change_prevents_execution(self):
        item = self.items["press-feed"]
        marking, rule = scoring_materials(item, IMAGE)
        files = [{"path": k, "content": v} for k, v in item.files.items()]
        with patch("app.grading.datasette.evaluate") as runner:
            for field in ("checks", "calls"):
                changed = deepcopy(rule)
                part = changed["criteria"][0]["probes"][0][field][0]
                part["expected" if field == "checks" else "expression"] = "changed"
                self.assertFalse(curated.matches(changed, marking.objective_sha256))
                with self.assertRaises(ValueError):
                    objective.evaluate(files, changed, IMAGE, "test")
            with self.assertRaises(ValueError):
                objective.evaluate(files, rule, "sha256:" + "b" * 64, "test")
            runner.assert_not_called()
            with patch.object(curated, "WORKER", "future driver"):
                objective.evaluate(files, rule, IMAGE, "test")
            self.assertEqual(runner.call_args.kwargs["worker"], curated.WORKER)

    def test_child_exit_is_local_and_dataclass_identity_survives(self):
        calls = [
            ("import os", "os._exit(17)", True),
            ("", "1", False),
            (
                "from dataclasses import make_dataclass\nA=make_dataclass('Booking', ['key'])\nB=make_dataclass('Booking', ['key'])",
                "[A(1)]",
                True,
            ),
            ("", "[B(1)]", False),
            ("", "[A(1)]", False),
        ]
        data = "".join(
            json.dumps(dict(op="observe", id=i, setup=s, expression=e, reset=r)) + "\n"
            for i, (s, e, r) in enumerate(calls)
        )
        reply = subprocess.run(
            [sys.executable, "-I", "-B", "-c", curated.WORKER],
            input=data,
            text=True,
            capture_output=True,
            check=True,
            timeout=15,
        )
        values = [json.loads(line)["value"] for line in reply.stdout.splitlines()]
        self.assertEqual(values[:2], [{"failed": True}] * 2)
        self.assertIn("value", values[2])
        self.assertNotEqual(values[2], values[3])
        self.assertEqual(values[2], values[4])

    @unittest.skipUnless(sys.platform == "linux", "production runsc worker")
    def test_timeout_does_not_block_next_method(self):
        requests = [
            dict(op="observe", id=i, setup="import time", expression=expr, reset=True)
            for i, expr in enumerate(("time.sleep(30)", "42"))
        ]
        reply = subprocess.run(
            [sys.executable, "-I", "-B", "-c", curated.WORKER],
            input="".join(json.dumps(r) + "\n" for r in requests),
            text=True,
            capture_output=True,
            check=True,
            timeout=12,
        )
        self.assertEqual(
            [json.loads(line)["value"] for line in reply.stdout.splitlines()],
            [{"failed": True}, {"value": 42}],
        )

    def test_unittest_value_equality_identity_and_exception_subclasses(self):
        from app.grading.curated_worker import observe
        from examples.curated_probes import probe

        for expression, expected in [("12.0", True), ("13", False)]:
            source = f"""class Test:
    def test_numeric(self):
        self.assertEqual({expression}, 12)
        with self.assertRaises(ValueError):
            throw()
"""
            p = probe(source, None, "test_numeric")

            def throw():
                raise UnicodeError

            channel = Mock()
            state = {"throw": throw}
            channel.call.side_effect = (
                lambda op, case, reset, setup, expression: observe(
                    state, setup, expression
                )
            )
            self.assertIs(curated.run_probe(channel, p), expected)
        self.assertFalse(
            curated.check_result(
                dict(op="assertIs", index=0, other=None, expected=True), [{"value": 1}]
            )
        )
        self.assertFalse(
            curated.check_result(
                dict(op="assertRaises", index=0, other=None, expected="ValueError"),
                [{"raised": ["KeyError"]}],
            )
        )
