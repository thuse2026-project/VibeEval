import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kitchen import Order, active, pickup_rounds


class Checks(unittest.TestCase):
    def test_fifo(self):
        rows = [Order(k, i, n) for i, (k, n) in enumerate(zip("ABCDE", [4, 3, 1, 2, 1]))]
        self.assertEqual(pickup_rounds(rows, 5), [("A",), ("B", "C"), ("D", "E")])
        # The latest order has the smallest number.
        mixed = [Order("A", 9, 1), Order("Z", 1, 3), Order("B", 1, 2)]
        self.assertEqual(pickup_rounds(mixed, 5), [("B", "Z"), ("A",)])

    def test_oversized(self):
        with self.assertRaises(ValueError):
            pickup_rounds([Order("A", 1, 2), Order("B", 2, 4)], 3)
        self.assertEqual(pickup_rounds([Order("B", 1, 8, True), Order("A", 1, 3)], 3), [("A",)])

    def test_empty(self):
        self.assertEqual(pickup_rounds([], 1), [])
        self.assertEqual(pickup_rounds([Order("X", 2, 2, True)], 1), [])
        self.assertEqual(pickup_rounds([Order("Z", 1, 1), Order("a", 1, 1)], 1), [("Z",), ("a",)])

    def test_iteration(self):
        rows = [Order("b", 2, 2), Order("c", 3, 1, True), Order("a", 0, 1)]
        before = rows.copy()
        answer = pickup_rounds(rows, 4)
        self.assertEqual(answer, [("a", "b")])
        answer.clear()
        self.assertEqual(pickup_rounds(iter(rows), 4), [("a", "b")])
        self.assertEqual(rows, before)
        self.assertEqual(active(rows), [before[0], before[2]])

    def test_capacity(self):
        for bad in [True, False, 0, -4, 1.0, "3", None]:
            with self.assertRaises(ValueError):
                pickup_rounds([], bad)


if __name__ == "__main__":
    unittest.main()
