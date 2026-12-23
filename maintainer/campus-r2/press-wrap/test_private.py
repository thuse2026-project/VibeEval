import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from columns import layout, words


class Checks(unittest.TestCase):
    def test_paragraphs(self):
        self.assertEqual(layout(["a", "b", "", " \t ", "c"], 8), ["a", "b", "", "", "c"])
        self.assertEqual(layout([], 4), [])

    def test_exact(self):
        self.assertEqual(layout(["abcdefgh x", "abcdefghi"], 4), ["abcd", "efgh", "x", "abcd", "efgh", "i"])
        self.assertEqual(layout(["xx yyy zz"], 4), ["xx", "yyy", "zz"])

    def test_unicode(self):
        self.assertEqual(layout(["ab 中 文", "校报"], 1), ["a", "b", "中", "文", "校", "报"])
        self.assertEqual(layout(["校报 a\n读者"], 4), ["校报 a", "读者"])

    def test_iterator(self):
        rows = [" x  a b", "cd"]
        before = rows.copy()
        self.assertEqual(layout(iter(rows), 3), ["x a", "b", "cd"])
        self.assertEqual(layout(rows, 9), ["x a b", "cd"])
        self.assertEqual(rows, before)
        self.assertEqual(words(" x\ty z "), ["x", "y", "z"])

    def test_width(self):
        for bad in [0, -1, False, True, "4", 3.0, None]:
            with self.assertRaises(ValueError):
                layout([], bad)


if __name__ == "__main__":
    unittest.main()
