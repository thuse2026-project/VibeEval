import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from matches import Item, available, suggest


class Public(unittest.TestCase):
    def test_ratio(self):
        rows = [Item("A", "bag", 5, ("red",)), Item("B", "bag", 5, ("red", "bag", "zip"))]
        self.assertEqual(suggest(rows, "bag", 5, ["red", "bag"], 2), ["B", "A"])
        self.assertEqual(suggest(rows, "bag", 5, ["red", "bag"], 1), ["B"])

    def test_eligible(self):
        rows = [Item("a", "K", 2, ("x",)), Item("b", "K", 2, ("x",), True),
                Item("c", "k", 2, ("x",)), Item("d", "K", 2, ("z",))]
        self.assertEqual(suggest(rows, "K", 2, ["x"], 5), ["a"])


if __name__ == "__main__":
    unittest.main()
