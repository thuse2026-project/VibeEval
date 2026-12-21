import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from allocation import Bid, allocate, demand


class Checks(unittest.TestCase):
    def test_ranks(self):
        rows = [Bid("A", ("X", "X", "Y")), Bid("B", ("Z", "Y"))]
        self.assertEqual(allocate({"Y": 1}, rows), {"A": None, "B": "Y"})
        self.assertEqual(allocate({"Y": 1}, rows[:1]), {"A": "Y"})

    def test_once(self):
        rows = [Bid("A", ("L", "M")), Bid("B", ("L",)), Bid("C", ("L", "M"))]
        self.assertEqual(allocate({"L": 2, "M": 1}, rows), {"A": "L", "B": "L", "C": "M"})

    def test_empty(self):
        self.assertEqual(allocate({}, []), {})
        bids = [Bid("q", ()), Bid("a", ("x",)), Bid("A", ("X",))]
        self.assertEqual(allocate({"X": 1, "x": 0}, bids), {"q": None, "a": None, "A": "X"})

    def test_stable(self):
        caps = {"L": 1, "M": 1}
        rows = [Bid("s2", ("?", "L", "L")), Bid("s1", ("M",))]
        result = allocate(caps, iter(rows))
        self.assertEqual(list(result.items()), [("s2", "L"), ("s1", "M")])
        self.assertEqual(caps, {"L": 1, "M": 1})
        self.assertEqual(demand(rows), {"L": 1, "?": 1, "M": 1})
        self.assertEqual(allocate(caps, rows), result)

    def test_invalid(self):
        for wrong in (-1, False, "2", 1.5, None):
            with self.assertRaises(ValueError):
                allocate({"X": wrong}, [])
        with self.assertRaises(ValueError):
            allocate({"X": 1}, [Bid("p", ("X",)), Bid("p", ())])


if __name__ == "__main__":
    unittest.main()
