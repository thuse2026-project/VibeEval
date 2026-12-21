import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from desk import Desk


class Checks(unittest.TestCase):
    def setUp(self):
        self.d = Desk([(" b ", "旧版", "S1"), ("A", "入门", "S2"),
                       ("B", " 新版 ", "S3"), ("C", " ", "S4")])

    def test_index(self):
        self.assertEqual(list(self.d.books), ["B", "A"])
        self.assertEqual((self.d.books["B"].title, self.d.books["B"].shelf), ("新版", "S3"))

    def test_hold(self):
        book = self.d.hold("r", " b ")
        self.assertIs(book, self.d.books["B"])
        self.assertIs(self.d.hold("r", "B"), book)
        self.assertIsNone(self.d.hold("s", "B"))
        self.assertEqual(self.d.events(), (("hold", "r", "B"),))

    def test_release(self):
        self.d.hold("r", "B")
        self.assertFalse(self.d.release("r", " b "))
        self.assertFalse(self.d.release("s", "B"))
        self.assertEqual([b.code for b in self.d.available()], ["A"])
        self.assertTrue(self.d.release("r", "B"))
        self.assertEqual([b.code for b in self.d.available()], ["B", "A"])

    def test_copy(self):
        self.d.hold("r", "B")
        saved = self.d.events()
        self.d.release("r", "B")
        self.assertEqual(saved, (("hold", "r", "B"),))
        self.assertEqual(self.d.events(), (*saved, ("release", "r", "B")))

    def test_unknown(self):
        before = self.d.events()
        with self.assertRaises(KeyError) as ctx:
            self.d.hold("t", " x ")
        self.assertEqual(ctx.exception.args, ("X",))
        self.assertEqual(self.d.events(), before)
        self.assertFalse(self.d.release("t", "X"))


if __name__ == "__main__":
    unittest.main()
