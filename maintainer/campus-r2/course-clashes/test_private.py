import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from schedule import Lesson, clashes, insert


def item(a, b, weeks=(1, 2), day=1):
    return Lesson("X", day, frozenset(weeks), a, b)


class Checks(unittest.TestCase):
    def test_contains(self):
        for a, b in ((9, 14), (10, 13), (11, 12), (12, 15)):
            x, y = item(10, 13), item(a, b)
            self.assertTrue(clashes(x, y))
            self.assertTrue(clashes(y, x))

    def test_edges(self):
        for a, b in ((8, 10), (12, 13), (13, 16)):
            x, y = item(10, 12), item(a, b)
            self.assertFalse(clashes(x, y))
            self.assertFalse(clashes(y, x))

    def test_independent(self):
        x = item(9, 12)
        self.assertFalse(clashes(x, item(9, 12, day=2)))
        self.assertFalse(clashes(x, item(9, 12, (3, 4))))

    def test_plan(self):
        plan = (item(1, 2), item(8, 10, (3, 5)))
        candidate = Lesson("Y", 1, frozenset({1, 3}), 7, 9)
        with self.assertRaises(ValueError):
            insert(plan, candidate)
        self.assertEqual(len(plan), 2)

    def test_append(self):
        x, y = item(8, 9), item(8, 9, (4,))
        self.assertEqual(insert((), x), (x,))
        plan = (x,)
        self.assertEqual(insert(plan, y), (x, y))
        self.assertEqual(plan, (x,))


if __name__ == "__main__":
    unittest.main()
