import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from board import Board
from events import Update


class Checks(unittest.TestCase):
    def setUp(self):
        self.b = Board()
        self.initial = [Update("B", "S", 2, 12), Update("A", "S", 1, 12), Update("B", "T", 1, 11)]
        self.b.accept(self.initial)

    def test_first(self):
        self.assertEqual(self.b.snapshot(), (1, tuple(self.initial)))
        self.assertEqual(self.b.arrivals("S", 10), [(2, "A"), (2, "B")])

    def test_stale(self):
        self.assertEqual(self.b.accept([Update("B", "S", 1, 5), Update("B", "S", 2, 16)]), 1)
        self.assertEqual(self.b.snapshot()[1][0].eta, 12)

    def test_remove(self):
        self.assertEqual(self.b.accept([Update("B", "S", 3, None), Update("A", "S", 2, 10)]), 2)
        self.assertEqual(self.b.arrivals("S", 10), [(0, "A")])
        self.assertEqual(self.b.arrivals("S", 11), [])

    def test_late(self):
        self.b.accept([Update("B", "S", 1, 5), Update("B", "S", 2, 16)])
        self.b.accept([Update("B", "S", 3, None), Update("A", "S", 2, 10)])
        self.assertEqual(self.b.accept([Update("B", "S", 2, 18)]), 2)
        self.assertEqual(self.b.arrivals("S", 10), [(0, "A")])
        self.assertEqual(self.b.arrivals("T", 10), [(1, "B")])

    def test_snapshot(self):
        old = self.b.snapshot()
        self.b.accept([Update("B", "S", 3, None), Update("A", "S", 2, 10)])
        self.assertEqual(self.b.accept([Update("B", "S", 4, 18)]), 3)
        self.assertEqual(self.b.arrivals("S", 11), [(7, "B")])
        self.assertEqual(old, (1, tuple(self.initial)))


if __name__ == "__main__":
    unittest.main()
