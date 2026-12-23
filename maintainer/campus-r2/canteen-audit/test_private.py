import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from settlement import Line, payable


class Checks(unittest.TestCase):
    def test_quantity(self):
        self.assertEqual(payable([Line(800, 2, True)], 100), 1500)

    def test_limit(self):
        lines = [Line(1500, 1, True), Line(600, 1, False)]
        self.assertEqual(payable(lines, 2000), 600)

    def test_boundary(self):
        self.assertEqual(payable([], 100), 0)
        self.assertEqual(payable([Line(1499, 1, True), Line(500, 1, False)], 50), 1999)
        self.assertEqual(payable([Line(1500, 1, True)], 50), 1450)
        self.assertEqual(payable([Line(1500, 1, True)], 0), 1500)


if __name__ == "__main__":
    unittest.main()
