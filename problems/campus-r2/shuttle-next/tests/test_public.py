import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dispatch import Closure, Trip, next_bus, timetable


class Checks(unittest.TestCase):
    def test_midnight(self):
        trips = [Trip("N", 15, "B"), Trip("N", 1300, "A")]
        self.assertEqual(next_bus(trips, [], "N", 1435), (1455, "B"))

    def test_closure(self):
        trips = [Trip("N", 25, "A"), Trip("N", 30, "B")]
        self.assertEqual(next_bus(trips, [Closure("N", 25, 30)], "N", 20), (30, "B"))


if __name__ == "__main__":
    unittest.main()
