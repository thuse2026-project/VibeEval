import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from results import Leg, finish_times


class Checks(unittest.TestCase):
    def test_extra(self):
        rows = [Leg("T", i, i) for i in (7, 1, 3, 4, 2)]
        self.assertEqual(finish_times(rows), [(6, "T")])

    def test_teams(self):
        rows = [Leg(k, i, 10) for i in (1, 2, 3) for k in ("a", "A")]
        rows += [Leg("a", 1, None), Leg("a", 1, None)]
        self.assertEqual(finish_times(rows), [(30, "A")])

    def test_replace(self):
        rows = [Leg("T", 3, 7), Leg("T", 2, 4), Leg("T", 1, 9), Leg("T", 2, None),
                Leg("T", 1, 2), Leg("T", 2, 0)]
        self.assertEqual(finish_times(rows), [(9, "T")])

    def test_order(self):
        rows = [Leg(k, i, t) for k, t in [("b", 2), ("A", 2), ("z", 1)] for i in (3, 2, 1)]
        before = rows.copy()
        expected = [(3, "z"), (6, "A"), (6, "b")]
        self.assertEqual(finish_times(iter(rows)), expected)
        self.assertEqual(finish_times(rows), expected)
        self.assertEqual(rows, before)

    def test_empty(self):
        self.assertEqual(finish_times([]), [])
        self.assertEqual(finish_times([Leg("A", 3, None), Leg("A", 1, 2)]), [])
        self.assertEqual(finish_times([Leg("A", 1, 1)] * 3), [])


if __name__ == "__main__":
    unittest.main()
