import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from refunds import Sale


class Checks(unittest.TestCase):
    def test_retry(self):
        s = Sale({"A": 50})
        s.refund("A", "p", 30)
        with self.assertRaises(ValueError):
            s.refund("A", "q", 21)
        self.assertTrue(s.refund("A", "q", 20))
        self.assertEqual(s.remaining("A"), 0)
        with self.assertRaises(ValueError):
            s.refund("A", "new", 1)

    def test_multi(self):
        s = Sale({"X": 40, "x": 30})
        for order, request, value in [("X", "r", 15), ("x", "r", 9), ("X", "R", 5)]:
            self.assertTrue(s.refund(order, request, value))
        self.assertEqual((s.remaining("X"), s.remaining("x")), (20, 21))

    def test_duplicate(self):
        s = Sale({"A": 8})
        s.refund("A", "r", 8)
        self.assertIs(s.refund("A", "r", 90), False)
        with self.assertRaises(ValueError):
            s.refund("A", "r", 0)
        self.assertEqual(s.remaining("A"), 0)

    def test_validation(self):
        s = Sale({"A": 5})
        with self.assertRaises(KeyError):
            s.refund("unknown", "r", 0)
        with self.assertRaises(KeyError):
            s.remaining("unknown")
        for value in [True, False, 0, -1, 1.5, "1", None]:
            with self.assertRaises(ValueError):
                s.refund("A", "r", value)
        self.assertTrue(s.refund("A", "r", 1))
        self.assertEqual(s.remaining("A"), 4)

    def test_snapshot(self):
        paid = {"A": 10, "B": 0}
        a, b = Sale(paid), Sale(paid)
        paid["A"] = 0
        a.refund("A", "r", 1)
        self.assertTrue(b.refund("A", "r", 2))
        self.assertEqual((a.remaining("A"), b.remaining("A")), (9, 8))
        with self.assertRaises(ValueError):
            a.refund("B", "r2", 1)


if __name__ == "__main__":
    unittest.main()
