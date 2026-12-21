import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from notices import Circulation, Loan


class Checks(unittest.TestCase):
    def test_window(self):
        service = Circulation([Loan("c", "A", 9), Loan("d", "A", 12), Loan("e", "A", 13)])
        self.assertEqual(service.notices(9, 3), {"A": [("c", 0), ("d", 3)]})

    def test_expired(self):
        service = Circulation([Loan("x", "B", 2), Loan("y", "B", 3, True)])
        self.assertEqual(service.notices(5, 1), {"B": [("x", -3)]})


if __name__ == "__main__":
    unittest.main()
