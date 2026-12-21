import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from fares import Tap, charges


def rides(*minutes):
    return [Tap("A", m) for m in minutes]


class Checks(unittest.TestCase):
    def test_repeat(self):
        self.assertEqual(charges(rides(2, 31, 33, 62, 63, 64)),
                         [200, 0, 200, 0, 0, 200])

    def test_cards(self):
        seq = [Tap("A", 0), Tap("a", 5), Tap("A", 20), Tap("A", 35), Tap("a", 35)]
        self.assertEqual(charges(seq), [200, 200, 0, 200, 0])

    def test_day(self):
        self.assertEqual(charges(rides(1430, 1450, 1461, 2901)), [200, 0, 200, 200])

    def test_equal(self):
        self.assertEqual(charges([]), [])
        self.assertEqual(charges(rides(0, 0, 0, 31)), [200, 0, 0, 200])

    def test_independent(self):
        rows = rides(100, 120, 151)
        before = rows.copy()
        self.assertEqual(charges(iter(rows)), [200, 0, 200])
        self.assertEqual(charges(rows), [200, 0, 200])
        self.assertEqual(charges(rides(152)), [200])
        self.assertEqual(rows, before)


if __name__ == "__main__":
    unittest.main()
