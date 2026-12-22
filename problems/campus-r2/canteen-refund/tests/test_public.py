import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from refunds import Sale


class Public(unittest.TestCase):
    def test_balance(self):
        s = Sale({"A": 100, "B": 100})
        self.assertIs(s.refund("A", "r", 70), True)
        with self.assertRaises(ValueError):
            s.refund("A", "s", 40)
        self.assertEqual(s.remaining("A"), 30)

    def test_scope(self):
        s = Sale({"A": 100, "B": 100})
        self.assertTrue(s.refund("A", "r", 70))
        self.assertIs(s.refund("B", "r", 20), True)
        self.assertEqual((s.remaining("A"), s.remaining("B")), (30, 80))


if __name__ == "__main__":
    unittest.main()
