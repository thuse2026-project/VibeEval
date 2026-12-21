import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dispatch import Closure, Trip, next_bus, timetable


class Checks(unittest.TestCase):
    def test_now(self):
        trips = [Trip("N", 5, "Z"), Trip("N", 5, "A"), Trip("N", 6, "B")]
        self.assertEqual(next_bus(trips, [], "N", 2885), (2885, "A"))

    def test_bound(self):
        self.assertIsNone(next_bus([Trip("N", 9, "B")], [Closure("N", 9, 10)], "N", 9))
        self.assertIsNone(next_bus([], [], "N", 0))
        self.assertEqual(next_bus([Trip("N", 4, "Q")], [], "N", 5), (1444, "Q"))
        trips = [Trip("N", 5, "first-tomorrow"), Trip("N", 1439, "last-today")]
        self.assertEqual(next_bus(trips, [], "N", 1430), (1439, "last-today"))

    def test_lines(self):
        trips = [Trip("N", 12, "x"), Trip("n", 2, "x")]
        closed = [Closure("n", 1440, 1500), Closure("N", 0, 30)]
        self.assertEqual(next_bus(trips, closed, "N", 1440), (1452, "x"))
        self.assertIsNone(next_bus(trips, [], "X", 0))

    def test_iterators(self):
        trips = [Trip("N", 20, "A"), Trip("N", 4, "B"), Trip("N", 1438, "C")]
        closed = [Closure("N", 1435, 1444), Closure("N", 1440, 1460)]
        expected = (1460, "A")
        self.assertEqual(next_bus(iter(trips), iter(closed), "N", 1430), expected)
        original = trips.copy(), closed.copy()
        self.assertEqual(next_bus(trips, closed, "N", 1430), expected)
        self.assertEqual((trips, closed), original)
        self.assertEqual(timetable(trips, "N"), [trips[1], trips[0], trips[2]])

    def test_validation(self):
        for t in (-1, True, 1.0, "3", None):
            with self.assertRaises(ValueError):
                next_bus([], [], "X", t)


if __name__ == "__main__":
    unittest.main()
