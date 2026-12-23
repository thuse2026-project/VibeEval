import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cutting import Piece, cutting_plan, total


class Public(unittest.TestCase):
    def test_kerf(self):
        pieces = [Piece("A", 6), Piece("B", 5), Piece("C", 3)]
        self.assertEqual(cutting_plan(pieces, 10, 1), [(("A", "C"), 0), (("B",), 5)])

    def test_ordering(self):
        pieces = [Piece("C", 4), Piece("B", 6), Piece("A", 6)]
        self.assertEqual(cutting_plan(pieces, 10, 0), [(("A", "C"), 0), (("B",), 4)])


if __name__ == "__main__":
    unittest.main()
