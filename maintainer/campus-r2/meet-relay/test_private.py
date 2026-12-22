import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from relay import Runner, team, times


class Checks(unittest.TestCase):
    def test_optimal(self):
        rows = [Runner("A", 10, 11, 40), Runner("B", 11, 40, 41),
                Runner("C", 40, 20, 12), Runner("D", None, 25, 22)]
        self.assertEqual(team(rows), (34, ("B", "A", "C")))

    def test_distinct(self):
        rows = [Runner("A", 1, 1, None), Runner("B", None, None, 2), Runner("C", None, None, 3)]
        self.assertIsNone(team(rows))

    def test_missing(self):
        self.assertIsNone(team([]))
        self.assertIsNone(team([Runner(k, 1, 1, 1) for k in "XY"]))
        self.assertIsNone(team([Runner(k, 1, 1, None) for k in "XYZW"]))

    def test_lexical(self):
        rows = [Runner("Z", 1, None, None), Runner("a", None, 2, 3),
                Runner("B", None, 2, 3), Runner("C", None, None, 3)]
        for data in (rows, rows[::-1]):
            self.assertEqual(team(data), (6, ("Z", "B", "C")))

    def test_inputs(self):
        rows = [Runner(str(i), i + 1, i + 1, i + 1) for i in reversed(range(40))]
        before = list(rows)
        self.assertEqual(team(iter(rows)), (6, ("0", "1", "2")))
        self.assertEqual(team(rows), (6, ("0", "1", "2")))
        self.assertEqual(rows, before)
        self.assertEqual(times(rows[0]), (40, 40, 40))


if __name__ == "__main__":
    unittest.main()
