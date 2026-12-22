import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from allocation import Bid, allocate, demand


class Checks(unittest.TestCase):
    def test_rounds(self):
        bids = [Bid("a", ("X", "B")), Bid("b", ("B",))]
        self.assertEqual(allocate({"B": 1}, bids), {"a": None, "b": "B"})

    def test_priority(self):
        rows = [Bid("z", ("X", "Y")), Bid("a", ("X", "Y"))]
        self.assertEqual(allocate({"X": 1, "Y": 1}, rows), {"z": "X", "a": "Y"})


if __name__ == "__main__":
    unittest.main()
