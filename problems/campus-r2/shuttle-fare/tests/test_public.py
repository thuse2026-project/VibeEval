import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from fares import Tap, charges


def rides(*minutes):
    return [Tap("A", m) for m in minutes]


class Checks(unittest.TestCase):
    def test_edge(self):
        self.assertEqual(charges(rides(0, 30)), [200, 0])

    def test_anchor(self):
        self.assertEqual(charges(rides(5, 25, 36)), [200, 0, 200])


if __name__ == "__main__":
    unittest.main()
