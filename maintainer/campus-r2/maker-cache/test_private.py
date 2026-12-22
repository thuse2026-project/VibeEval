import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cache import Preview


class Checks(unittest.TestCase):
    def through(self, step):
        p = Preview(2)
        a = {"layers": 2, "repeat": 3}

        def show(name, options):
            return p.show(name, options), p.models(), p.renders

        first = show(" Box ", a)
        second = show("BOX", {"repeat": 3, "layers": 2})
        if step == 1:
            return first, second
        cup = show("Cup", {})
        box = show("box", a)
        if step == 2:
            return cup, box
        a["layers"] = 3
        changed = show("Box", a)
        if step == 3:
            return changed
        old = show("box", {"layers": 2, "repeat": 3})
        again = show("cup", {})
        return old, again, list(p._cache.values())

    def test_key(self):
        self.assertEqual(self.through(1), ((6, ("box",), 1),) * 2)

    def test_touch(self):
        self.assertEqual(self.through(2), ((1, ("box", "cup"), 2), (6, ("cup", "box"), 2)))

    def test_options(self):
        self.assertEqual(self.through(3), (9, ("box", "box"), 3))

    def test_eviction(self):
        self.assertEqual(self.through(4), ((6, ("box", "box"), 3), (1, ("box", "cup"), 4), [6, 1]))

    def test_zero(self):
        z = Preview(0)
        with self.assertRaises(KeyError) as err:
            z.show("A", {})
        self.assertEqual(err.exception.args, (("a", ()),))
        self.assertEqual(z.models(), ())
        self.assertEqual(z.renders, 1)


if __name__ == "__main__":
    unittest.main()
