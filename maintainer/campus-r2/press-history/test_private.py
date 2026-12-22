import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from editor import Editor


class Checks(unittest.TestCase):
    def setUp(self):
        self.e = Editor(" A ", ["x", "y", "x"])

    def through(self, step):
        e = self.e
        self.assertFalse(e.save("A", ["x", "x", "y"]))
        if step >= 2:
            self.assertTrue(e.save("B"))
            self.assertTrue(e.save("C"))
            self.assertTrue(e.undo())
            self.assertTrue(e.undo())
        if step >= 3:
            self.assertFalse(e.save(" A ", ["x", "y"]))
            self.assertTrue(e.redo())
        if step >= 4:
            self.assertTrue(e.undo())
            self.assertTrue(e.save("A", ["y", "x"]))
            self.assertFalse(e.redo())

    def state(self):
        e = self.e
        return e.current.title, [d.title for d in e.past], [d.title for d in e.future]

    def test_normalize(self):
        self.through(1)
        self.assertEqual(self.state(), ("A", [], []))
        self.assertEqual(self.e.current.tags, ("x", "y"))

    def test_stack(self):
        self.through(2)
        self.assertEqual(self.state(), ("A", [], ["C", "B"]))

    def test_unchanged(self):
        self.through(3)
        self.assertEqual(self.state(), ("B", ["A"], ["C"]))

    def test_branch(self):
        self.through(4)
        self.assertEqual(self.state(), ("A", ["A"], []))
        self.assertEqual(self.e.past[0].tags, ("x", "y"))
        self.assertEqual(self.e.current.tags, ("y", "x"))

    def test_boundary(self):
        self.through(4)
        for operation, expected, tags in [(self.e.undo, True, ("x", "y")),
                                          (self.e.undo, False, ("x", "y")),
                                          (self.e.redo, True, ("y", "x"))]:
            self.assertIs(operation(), expected)
            self.assertEqual(self.e.current.tags, tags)


if __name__ == "__main__":
    unittest.main()
