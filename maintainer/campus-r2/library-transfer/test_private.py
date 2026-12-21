import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from stock import Stock


class Checks(unittest.TestCase):
    def test_after_failure(self):
        s = Stock({"A": 4, "B": 2, "C": 7})
        with self.assertRaises(ValueError):
            s.move("A", "B", 5)
        self.assertEqual(s.move("A", "C", 4), (0, 11))
        self.assertEqual(s.snapshot(), {"A": 0, "B": 2, "C": 11})

    def test_reverse(self):
        s = Stock({"A": 8, "B": 1, "C": 3})
        self.assertEqual(s.move("A", "B", 5), (3, 6))
        self.assertEqual(s.move("B", "C", 2), (4, 5))
        self.assertEqual(s.move("C", "A", 5), (0, 8))
        self.assertEqual(sum(s.snapshot().values()), 12)

    def test_empty(self):
        s = Stock({"A": 2, "B": 0})
        self.assertEqual(s.move("A", "B", 2), (0, 2))
        self.assertEqual(s.move("B", "A", 2), (0, 2))

    def test_invalid(self):
        s = Stock({"A": 5, "B": 0})
        for n in (False, True, 0, -2, 1.0, "1"):
            with self.assertRaises(ValueError):
                s.move("A", "B", n)
        for args in (("A", "A", 1), ("X", "X", 1), ("A", "X", 0)):
            with self.assertRaises(ValueError):
                s.move(*args)
        for args in (("A", "X", 1), ("X", "A", 1)):
            with self.assertRaises(KeyError):
                s.move(*args)
        self.assertEqual(s.snapshot(), {"A": 5, "B": 0})

    def test_isolation(self):
        original = {"a": 4, "A": 0}
        s = Stock(original)
        other = Stock(original)
        before = s.snapshot()
        s.move("a", "A", 1)
        self.assertEqual(before, original)
        before.clear()
        self.assertEqual(s.snapshot(), {"a": 3, "A": 1})
        self.assertEqual(other.snapshot(), {"a": 4, "A": 0})


if __name__ == "__main__":
    unittest.main()
