import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from schedule import Lesson, clashes, insert


def item(a, b, weeks=(1, 2), day=1):
    return Lesson("X", day, frozenset(weeks), a, b)


class Checks(unittest.TestCase):
    def test_weeks(self):
        self.assertTrue(clashes(item(9, 11), item(10, 13, (2, 3))))

    def test_earlier(self):
        self.assertTrue(clashes(item(10, 12), item(9, 11)))


if __name__ == "__main__":
    unittest.main()
