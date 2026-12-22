import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from boarding import Group, board


class Checks(unittest.TestCase):
    def test_count(self):
        a, b = Group("A", "p", 2), Group("A", "q", 2)
        self.assertEqual(board([a, b], "A", 3), (["p"], [b]))

    def test_fifo(self):
        a, b = Group("A", "p", 3), Group("A", "q", 1)
        self.assertEqual(board([a, b], "A", 2), ([], [a, b]))

    def test_mixed(self):
        x, a, y = Group("B", "x", 3), Group("A", "p", 1), Group("B", "y", 2)
        self.assertEqual(board([x, a, y], "A", 1), (["p"], [x, y]))


if __name__ == "__main__":
    unittest.main()
