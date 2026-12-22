import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bulletin import Article, front_page


class Checks(unittest.TestCase):
    def test_fill(self):
        items = [Article("a", "n", False, 9, None), Article("b", "n", True, 8, None)]
        self.assertEqual(front_page(items, "n", 10, 1), ["b"])

    def test_expiry(self):
        self.assertEqual(front_page([Article("x", "n", True, 4, 10)], "n", 10, 1), [])

    def test_order(self):
        items = [Article("c", "n", True, 9, 11), Article("b", "n", True, 10, None),
                 Article("a", "n", True, 10, 12), Article("d", "k", True, 10, None),
                 Article("e", "n", True, 11, None)]
        self.assertEqual(front_page(items, "n", 10, 5), ["a", "b", "c"])
        self.assertEqual(front_page(items, "n", 10, 0), [])


if __name__ == "__main__":
    unittest.main()
