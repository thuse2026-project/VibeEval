import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from matches import Item, available, suggest


class Checks(unittest.TestCase):
    def test_normalize(self):
        rows = [Item("A", "K", 4, (" x ", "Y", "Y", "")), Item("B", "K", 4, ("X", "y")),
                Item("C", "K", 4, (" ", ""))]
        self.assertEqual(suggest(rows, "K", 4, ["X", " y ", "x", " "], 5), ["A", "B"])
        self.assertEqual(suggest(rows, "K", 4, [" "], 5), [])

    def test_bounds(self):
        rows = [Item(k, "K", d, ("x",)) for k, d in [("b", 7), ("B", 13), ("Z", 9), ("A", 6), ("D", 14)]]
        self.assertEqual(suggest(rows, "K", 10, ["x"], 8), ["Z", "B", "b"])

    def test_precision(self):
        query = ("x", "y")
        a = Item("A", "K", 2, query + ("a", "b", "c"))
        b = Item("B", "K", 5, ("x",))
        self.assertEqual(suggest([a, b], "K", 2, query, 2), ["B", "A"])
        many = tuple(str(i) for i in range(40))
        rows = [Item("A", "K", 2, many + ("x",)), Item("B", "K", 3, many[:-1] + ("x",))]
        self.assertEqual(suggest(rows, "K", 2, ["x"], 2), ["B", "A"])

    def test_iterators(self):
        rows = [Item("z", "k", 1, ("x",)), Item("a", "k", 1, ("x",))]
        before = rows.copy()
        self.assertEqual(suggest(iter(rows), "k", 1, iter(["x"]), 4), ["a", "z"])
        self.assertEqual(suggest(rows, "k", 1, ["x"], 2), ["a", "z"])
        self.assertEqual(rows, before)
        self.assertEqual(available(rows + [Item("c", "k", 1, (), True)]), before)
        self.assertEqual(suggest([], "k", 1, [], 4), [])

    def test_limit(self):
        self.assertEqual(suggest([Item("a", "K", 2, ("x",))], "K", 2, ["x"], 0), [])
        for bad in [True, False, -1, 2.0, None, "2"]:
            with self.assertRaises(ValueError):
                suggest([], "K", 1, [], bad)


if __name__ == "__main__":
    unittest.main()
