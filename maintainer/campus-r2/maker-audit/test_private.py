import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sheets import Batch, purchase


class Checks(unittest.TestCase):
    def test_ceil(self):
        self.assertEqual(purchase([Batch("木", 5, 4)]), {"木": 2})

    def test_add(self):
        self.assertEqual(purchase([Batch("木", 8, 4), Batch("木", 3, 3)]), {"木": 3})

    def test_separate(self):
        self.assertEqual(purchase([]), {})
        self.assertEqual(purchase([Batch("A", 4, 2), Batch("a", 3, 1)]), {"A": 2, "a": 3})


if __name__ == "__main__":
    unittest.main()
