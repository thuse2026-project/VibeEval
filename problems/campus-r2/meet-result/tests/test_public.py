import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from results import Leg, finish_times


class Public(unittest.TestCase):
    def test_cancel(self):
        events = [Leg("A", 1, 10), Leg("A", 2, 11), Leg("A", 3, 12), Leg("A", 2, None)]
        self.assertEqual(finish_times(events), [])

    def test_missing(self):
        events = [Leg("B", 1, 10), Leg("B", 2, 11), Leg("B", 4, 9)]
        self.assertEqual(finish_times(events), [])


if __name__ == "__main__":
    unittest.main()
