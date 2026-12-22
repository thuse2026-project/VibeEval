import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from stock import Stock


class Checks(unittest.TestCase):
    def test_add(self):
        s = Stock({"A": 5, "B": 3})
        self.assertEqual(s.move("A", "B", 2), (3, 5))
        self.assertEqual(s.snapshot(), {"A": 3, "B": 5})

    def test_atomic(self):
        s = Stock({"A": 1, "B": 0})
        with self.assertRaises(ValueError):
            s.move("A", "B", 2)
        self.assertEqual(s.snapshot(), {"A": 1, "B": 0})


if __name__ == "__main__":
    unittest.main()
