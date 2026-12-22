import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from meter import Reading, usage


class Checks(unittest.TestCase):
    def test_repeated(self):
        rows = [Reading("A", value) for value in (8, 8, 2, 6, 3, 3, 4)]
        self.assertEqual(usage(rows), {"A": 18})

    def test_mixed(self):
        rows = [Reading(k, x) for k, x in [("a", 2), ("A", 7), ("a", 8),
                                             ("A", 2), ("a", 1), ("A", 5)]]
        self.assertEqual(usage(rows), {"a": 9, "A": 12})

    def test_zero(self):
        self.assertEqual(usage([]), {})
        self.assertEqual(usage([Reading("T", 0), Reading("T", 0)]), {"T": 0})
        self.assertEqual(usage([Reading("T", i) for i in (8, 0, 2)]), {"T": 10})

    def test_monotone(self):
        rows = [Reading("A", i) for i in (3, 3, 5, 5, 11, 11)]
        self.assertEqual(usage(rows), {"A": 11})

    def test_isolation(self):
        rows = [Reading("X", 1), Reading("X", 6)]
        before = rows.copy()
        totals = usage(rows)
        totals["X"] = 50
        self.assertEqual(usage(iter(rows)), {"X": 6})
        self.assertEqual(usage([Reading("X", 4)]), {"X": 4})
        self.assertEqual(rows, before)


if __name__ == "__main__":
    unittest.main()
