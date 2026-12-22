import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bins import Bins


class Public(unittest.TestCase):
    def test_separate(self):
        b = Bins(["E", "W"])
        b.store("E", "pen")
        self.assertIsNone(b.take("W"))
        self.assertEqual(b.items("E"), ["pen"])

    def test_outside(self):
        b = Bins(["E"])
        b.store("E", "pen")
        b.items("E").clear()
        self.assertEqual(b.items("E"), ["pen"])


if __name__ == "__main__":
    unittest.main()
