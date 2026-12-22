import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from feed import Story, page


class Public(unittest.TestCase):
    def test_same_day(self):
        rows = [Story(1, 5, "甲"), Story(2, 5, "乙"), Story(3, 4, "丙")]
        self.assertEqual(page(rows, 3, (5, 1)), (["乙", "丙"], None))

    def test_last(self):
        rows = [Story(1, 5, "甲"), Story(2, 5, "乙")]
        self.assertEqual(page(rows, 2), (["甲", "乙"], None))


if __name__ == "__main__":
    unittest.main()
