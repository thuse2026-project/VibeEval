import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from claims import Claim, counts


class Checks(unittest.TestCase):
    def test_site(self):
        rows = [Claim("A", "1", "书籍", False), Claim("B", "1", "书籍", False)]
        self.assertEqual(counts(rows), {"书籍": 2})

    def test_last(self):
        rows = [Claim("A", "1", "书籍", False), Claim("A", "1", "书籍", True)]
        self.assertEqual(counts(rows), {})

    def test_aggregate(self):
        a = Claim("A", "1", "书籍", False)
        self.assertEqual(counts([]), {})
        self.assertEqual(counts([a, a, Claim("B", "2", "书籍", False),
                                 Claim("B", "3", "手表", True)]), {"书籍": 2})


if __name__ == "__main__":
    unittest.main()
