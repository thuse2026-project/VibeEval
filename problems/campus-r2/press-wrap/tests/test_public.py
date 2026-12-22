import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from columns import layout, words


class Public(unittest.TestCase):
    def test_spacing(self):
        self.assertEqual(layout(["  aa\tb    cc  d "], 4), ["aa b", "cc d"])

    def test_tail(self):
        self.assertEqual(layout(["ab abcdef x", "  ", "Hi"], 4), ["ab", "abcd", "ef x", "", "Hi"])


if __name__ == "__main__":
    unittest.main()
