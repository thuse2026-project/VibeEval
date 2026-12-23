import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from feed import Story, page


class Checks(unittest.TestCase):
    def test_walk(self):
        rows = [Story(n, d, str(n)) for n, d in [(4, 8), (2, 9), (3, 9), (5, 6), (1, 9)]]
        cursor = None
        for titles, end in [(["1", "2"], (9, 2)), (["3", "4"], (8, 4)), (["5"], None)]:
            got, cursor = page(rows, 2, cursor)
            self.assertEqual((got, cursor), (titles, end))

    def test_deleted(self):
        rows = [Story(1, 3, "旧"), Story(5, 4, "后"), Story(2, 4, "前"), Story(8, 6, "新")]
        self.assertEqual(page(rows, 3, (4, 3)), (["后", "旧"], None))
        self.assertEqual(page(rows, 1, (2, 1)), ([], None))

    def test_duplicates(self):
        rows = [Story(11, 2, "同题"), Story(7, 2, "同题")]
        self.assertEqual(page(rows, 1), (["同题"], (2, 7)))
        self.assertEqual(page(rows, 1, (2, 7)), (["同题"], None))
        self.assertEqual(page(rows, 3), (["同题", "同题"], None))

    def test_input(self):
        rows = [Story(5, 1, "b"), Story(9, 3, "a")]
        before = rows.copy()
        self.assertEqual(page([], 3), ([], None))
        self.assertEqual(page(iter(rows), 5), (["a", "b"], None))
        self.assertEqual(page(rows, 1), (["a"], (3, 9)))
        self.assertEqual(rows, before)

    def test_limit(self):
        for bad in [0, -1, True, False, 1.0, None, "1"]:
            with self.assertRaises(ValueError):
                page([], bad)


if __name__ == "__main__":
    unittest.main()
