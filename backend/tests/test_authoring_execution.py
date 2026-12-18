"""Trace a small self-contained fixture. Project sources only run under gVisor."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.authoring import execution
from app.authoring.opencode import RunError
from app.grading.python_scenarios import Scenario


class WitnessTests(unittest.TestCase):
    def setUp(self):
        self.case = Scenario(
            key="sample",
            name="追加",
            steps=[dict(target="sample.record", args=[[3], 2])],
            expected=[dict(value=[3, 2])],
        )
        self.files = {
            "sample.py": (
                "def record(data,n):\n"
                "    hidden='not part of the record'\n"
                "    if n>0:\n"
                "        data.append(n)\n"
                "    else:\n"
                "        data.clear()\n"
                "    return data\n"
            )
        }

    def test_observed_lines_and_input_effects_do_not_collect_locals(self):
        with tempfile.TemporaryDirectory() as path:
            Path(path, "sample.py").write_text(self.files["sample.py"])
            program = execution.DRIVER.replace('"/workspace"', json.dumps(path))
            reply = subprocess.run(
                [sys.executable, "-I", "-c", program],
                input=json.dumps(
                    dict(id="r", op="observe", steps=self.case.model_dump()["steps"])
                )
                + "\n",
                capture_output=True,
                check=True,
                text=True,
                timeout=10,
            )
        self.assertNotIn("hidden", reply.stdout)
        self.assertNotIn("not part", reply.stdout)
        result = execution.checked(
            self.case, self.files, json.loads(reply.stdout)["value"], self.case.expected
        )
        self.assertEqual(
            result,
            [
                dict(
                    step=1,
                    lines={"sample.py": [2, 3, 4, 7]},
                    arguments={"1": dict(changed=True, returned=True)},
                )
            ],
        )

    def test_stale_observations_unread_paths_and_foreign_steps_are_rejected(self):
        for visits in [
            [],
            [[[["other.py", 1]], []]],
            [[[["sample.py", 8]], []]],
            [[[], [[True, False, False]]]],
            [[[], [[1, False, 1]]]],
        ]:
            with self.assertRaises(ValueError):
                execution.checked(
                    self.case,
                    self.files,
                    dict(plain={"observations": self.case.expected}, visits=visits),
                    self.case.expected,
                )
        with self.assertRaisesRegex(RunError, "UNSTABLE_CHECK"):
            execution.checked(
                self.case,
                self.files,
                dict(plain={"observations": [{"value": [3, 2.0]}]}, visits=[[[], []]]),
                self.case.expected,
            )
