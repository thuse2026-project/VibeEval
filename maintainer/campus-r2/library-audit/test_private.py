import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from fees import Return, invoice


class Checks(unittest.TestCase):
    def test_grace(self):
        self.assertEqual(invoice([Return("r", "a", 3)], "r"), 50)

    def test_sum(self):
        rows = [Return("r", "a", 14), Return("r", "b", 15)]
        self.assertEqual(invoice(rows, "r"), 1200)

    def test_other(self):
        self.assertEqual(invoice([Return("s", "a", 9), Return("r", "b", 2)], "r"), 0)
        self.assertEqual(invoice([Return("r", "a", 20)], "r"), 600)


if __name__ == "__main__":
    unittest.main()
