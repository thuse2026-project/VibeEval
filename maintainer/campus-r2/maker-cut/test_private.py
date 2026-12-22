import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cutting import Piece, cutting_plan, total


class Checks(unittest.TestCase):
    def test_first(self):
        pieces = [Piece(k, n) for k, n in zip("ABCD", [9, 7, 4, 1])]
        self.assertEqual(cutting_plan(pieces, 12, 0), [(("A", "D"), 2), (("B", "C"), 1)])
        # The longest piece sorts last by code.
        mixed = [Piece("A", 3), Piece("Z", 7), Piece("B", 5)]
        self.assertEqual(cutting_plan(mixed, 10, 0), [(("Z", "A"), 0), (("B",), 5)])

    def test_saw(self):
        parts = [Piece("c", 2), Piece("a", 2), Piece("b", 2), Piece("d", 1)]
        self.assertEqual(cutting_plan(parts, 8, 1), [(("a", "b", "c"), 0), (("d",), 7)])
        self.assertEqual(cutting_plan([Piece("x", 4), Piece("y", 1)], 4, 5),
                         [(("x",), 0), (("y",), 3)])

    def test_invalid(self):
        for bad in [0, -1, True, 3.0, None, "3"]:
            with self.assertRaises(ValueError):
                cutting_plan([], bad, 0)
        for bad in [-1, False, 2.0, None, "2"]:
            with self.assertRaises(ValueError):
                cutting_plan([], 3, bad)
        with self.assertRaises(ValueError):
            cutting_plan([Piece("X", 1), Piece("Y", 5)], 4, 0)

    def test_iterator(self):
        pieces = [Piece("z", 2), Piece("a", 4)]
        before = pieces.copy()
        self.assertEqual(cutting_plan([], 1, 1), [])
        self.assertEqual(cutting_plan(iter(pieces), 7, 1), [(("a", "z"), 0)])
        self.assertEqual(cutting_plan(pieces, 7, 1), [(("a", "z"), 0)])
        self.assertEqual(pieces, before)
        self.assertEqual(total(pieces), 6)

    def test_tight(self):
        parts = [Piece("a", 5), Piece("B", 5)]
        self.assertEqual(cutting_plan(parts, 10, 1), [(("B",), 5), (("a",), 5)])


if __name__ == "__main__":
    unittest.main()
