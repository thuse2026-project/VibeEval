import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from scores import Submission, current


class Checks(unittest.TestCase):
    def test_zero(self):
        rows = [Submission("r", "A", 1, 80), Submission("r", "A", 2, 0)]
        self.assertEqual(current(rows, "r"), {"A": 0})

    def test_tie(self):
        rows = [Submission("r", "A", 2, 80), Submission("r", "A", 2, 60)]
        self.assertEqual(current(rows, "r"), {"A": 80})

    def test_mixed(self):
        rows = [Submission("r", "A", 2, 75), Submission("r", "A", 1, 95),
                Submission("r", "A", 3, None), Submission("s", "A", 4, 66)]
        self.assertEqual(current(rows, "r"), {"A": 75})


if __name__ == "__main__":
    unittest.main()
