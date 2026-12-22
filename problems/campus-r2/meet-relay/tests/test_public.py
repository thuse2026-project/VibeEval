import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from relay import Runner, team, times


class Public(unittest.TestCase):
    def test_eligible(self):
        rows = [Runner("A", 10, 9, None), Runner("B", 11, None, None), Runner("C", None, None, 12)]
        self.assertEqual(team(rows), (32, ("B", "A", "C")))

    def test_tie(self):
        rows = [Runner(k, 10, 10, 10) for k in "CAB"]
        self.assertEqual(team(rows), (30, ("A", "B", "C")))


if __name__ == "__main__":
    unittest.main()
