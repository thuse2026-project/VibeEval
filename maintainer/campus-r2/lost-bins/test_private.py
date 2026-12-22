import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bins import Bins


class Checks(unittest.TestCase):
    def test_same_name(self):
        b = Bins(iter(["a", "A"]))
        b.store("a", "key")
        b.store("A", "key")
        self.assertEqual(b.take("A"), "key")
        self.assertEqual(b.items("a"), ["key"])
        self.assertEqual(b.items("A"), [])

    def test_old(self):
        b = Bins(["A"])
        b.store("A", "x")
        old = b.items("A")
        b.store("A", "y")
        self.assertEqual(b.take("A"), "x")
        self.assertIsNot(old, b.items("A"))
        self.assertEqual(old, ["x"])
        self.assertEqual(b.items("A"), ["y"])

    def test_unknown(self):
        b = Bins(["a", "b"])
        b.store("a", "book")
        for op in (lambda: b.store("x", "t"), lambda: b.take("x"), lambda: b.items("x")):
            with self.assertRaises(KeyError):
                op()
        self.assertEqual(b.items("a"), ["book"])
        self.assertEqual(b.items("b"), [])

    def test_fifo(self):
        b = Bins(["E"])
        self.assertIsNone(b.store("E", "x"))
        b.store("E", "X")
        with self.assertRaises(ValueError):
            b.store("E", "x")
        self.assertEqual(b.items("E"), ["x", "X"])
        self.assertEqual(b.take("E"), "x")
        b.store("E", "x")
        self.assertEqual(b.items("E"), ["X", "x"])

    def test_instances(self):
        a, b = Bins(["E"]), Bins(["E"])
        a.store("E", "x")
        self.assertIsNone(b.take("E"))
        self.assertEqual(b.items("E"), [])
        self.assertEqual(a.take("E"), "x")
        self.assertIsNone(a.take("E"))


if __name__ == "__main__":
    unittest.main()
