import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from notices import Circulation, Loan


class Checks(unittest.TestCase):
    def test_order(self):
        service = Circulation([Loan("x", "Z", 1), Loan("b", "A", 4), Loan("z", "A", 3),
                               Loan("a", "A", 4), Loan("q", "a", 4)])
        data = service.notices(2, 2)
        self.assertEqual(list(data), ["A", "Z", "a"])
        self.assertEqual(data["A"], [("z", 1), ("a", 2), ("b", 2)])
        self.assertEqual(data["a"], [("q", 2)])

    def test_zero(self):
        service = Circulation([Loan("t", "A", 8), Loan("u", "C", 9), Loan("s", "A", 2)])
        self.assertEqual(service.notices(8, 0), {"A": [("s", -6), ("t", 0)]})

    def test_empty(self):
        for loans in ([], [Loan("a", "A", 0, True)], [Loan("b", "B", 6)]):
            self.assertEqual(Circulation(loans).notices(0, 5), {})

    def test_isolation(self):
        loans = [Loan("x", "B", 4), Loan("q", "A", 3, True)]
        service = Circulation(iter(loans))
        first = service.notices(3, 1)
        first["B"].clear()
        first["X"] = []
        self.assertEqual(service.notices(3, 1), {"B": [("x", 1)]})
        self.assertEqual(service.outstanding(), (loans[0],))
        self.assertEqual(service.notices(0, 0), {})

    def test_validate(self):
        for wrong in (-1, 0.5, None, True, "1"):
            for args in ((wrong, 2), (1, wrong)):
                with self.assertRaises(ValueError):
                    Circulation([]).notices(*args)


if __name__ == "__main__":
    unittest.main()
