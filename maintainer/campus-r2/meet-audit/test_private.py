import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from podium import Jump, ranking


class Checks(unittest.TestCase):
    def test_best(self):
        self.assertEqual(ranking([Jump("A", 500), Jump("A", 450)]), [(1, "A", 500)])

    def test_rank(self):
        data = [Jump("B", 500), Jump("A", 500), Jump("C", 480)]
        self.assertEqual(ranking(data), [(1, "A", 500), (1, "B", 500), (3, "C", 480)])

    def test_fouls(self):
        self.assertEqual(ranking([]), [])
        self.assertEqual(ranking([Jump("X", 300, True)]), [])
        data = [Jump("B", 0), Jump("A", 0), Jump("B", 99, True), Jump("C", 100, True)]
        self.assertEqual(ranking(data), [(1, "A", 0), (1, "B", 0)])


if __name__ == "__main__":
    unittest.main()
