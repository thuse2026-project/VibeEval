import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from kitchen import Order, active, pickup_rounds


class Public(unittest.TestCase):
    def test_batches(self):
        rows = [Order("A", 1, 3), Order("B", 2, 3), Order("C", 3, 2)]
        self.assertEqual(pickup_rounds(rows, 5), [("A",), ("B", "C")])

    def test_ready(self):
        rows = [Order("a", 4, 1), Order("C", 1, 1), Order("B", 1, 1), Order("X", 0, 1, True)]
        self.assertEqual(pickup_rounds(rows, 3), [("B", "C", "a")])


if __name__ == "__main__":
    unittest.main()
