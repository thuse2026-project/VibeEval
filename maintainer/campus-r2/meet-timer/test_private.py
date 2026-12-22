import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from gate import Hit, crossings
from laps import best, complete


class Checks(unittest.TestCase):
    def setUp(self):
        self.hits = [Hit("B", 0), Hit("A", 1), Hit("B", 3), Hit("B", 5),
                     Hit("A", 6), Hit("B", 10), Hit("A", 13), Hit("C", 14)]

    def test_gap(self):
        self.assertEqual(list(crossings(self.hits, 5)), self.hits[:2] + self.hits[3:])

    def test_laps(self):
        self.assertEqual(list(complete(self.hits)), [("B", 5), ("A", 5), ("B", 5), ("A", 7)])

    def test_best(self):
        self.assertEqual(best(self.hits), [(5, "A"), (5, "B")])

    def test_longer(self):
        self.assertEqual(list(complete(self.hits, 6)), [("B", 10), ("A", 12)])

    def test_iterator(self):
        it = iter(self.hits)
        g = complete(it)
        self.assertEqual(next(g), ("B", 5))
        self.assertEqual(next(it), Hit("A", 6))
        self.assertEqual(list(g), [("B", 5), ("A", 12)])


if __name__ == "__main__":
    unittest.main()
