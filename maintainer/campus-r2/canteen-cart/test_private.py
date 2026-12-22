import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cart import Cart


class Checks(unittest.TestCase):
    def setUp(self):
        self.c = Cart([("A", 500), ("B", 0), ("A", 600), ("A", -1), ("C", -5)])

    def through(self, step):
        c = self.c
        c.add("A", 2)
        self.first = c.menu["A"]
        c.refresh([("A", 600)])
        c.add("A")
        if step >= 3:
            self.old = c.receipt()
            c.refresh([("A", 700), ("B", 0)])
            c.add("A")
        if step >= 4:
            c.add("B")
            c.add("A", 2)
            c.refresh([])

    def test_menu(self):
        self.assertEqual([(k, v.price) for k, v in self.c.menu.items()], [("A", 600), ("B", 0)])

    def test_equal(self):
        self.through(2)
        self.assertIsNot(self.first, self.c.menu["A"])
        self.assertEqual(self.c.receipt(), (("A", 600, 3),))
        self.assertEqual(self.c.quote(), 1800)

    def test_prices(self):
        self.through(3)
        self.assertEqual(self.old, (("A", 600, 3),))
        self.assertEqual(self.c.receipt(), self.old + (("A", 700, 1),))
        self.assertEqual(self.c.quote(), 2500)

    def test_adjacent(self):
        self.through(4)
        self.assertEqual(self.c.receipt(), (("A", 600, 3), ("A", 700, 1), ("B", 0, 1), ("A", 700, 2)))
        self.assertEqual(self.c.quote(), 3900)

    def test_errors(self):
        self.through(4)
        before = self.c.receipt()
        with self.assertRaises(ValueError):
            self.c.add("A", 0)
        with self.assertRaises(KeyError) as err:
            self.c.add("A", 1)
        self.assertEqual(err.exception.args, ("A",))
        self.assertEqual(self.c.receipt(), before)
        self.assertEqual(self.c.quote(), 3900)


if __name__ == "__main__":
    unittest.main()
