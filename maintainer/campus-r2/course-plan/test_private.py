import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from planner import Planner


class Checks(unittest.TestCase):
    def setUp(self):
        self.p = Planner([("A", []), ("B", ["A"]), ("C", ["A"]), ("D", ["B", "C", "B"])])

    def test_graph(self):
        self.assertEqual(self.p.graph["D"], ("B", "C"))
        self.assertEqual(self.p.graph["A"], ())

    def test_plan(self):
        self.assertEqual(self.p.plan("D"), ["A", "B", "C", "D"])

    def test_completed(self):
        done = ["B"]
        self.assertEqual(self.p.plan("D", done), ["A", "C", "D"])
        self.assertEqual(done, ["B"])
        self.assertEqual(self.p.plan("D", ["D"]), [])

    def test_cycle(self):
        q = Planner([("D", ["B"]), ("B", ["C"]), ("C", ["B"])])
        with self.assertRaises(ValueError) as err:
            q.plan("D")
        self.assertEqual(err.exception.args, (("B", "C", "B"),))
        self.assertEqual(q.plan("D", ["C"]), ["B", "D"])

    def test_missing(self):
        q = Planner([("D", ["M"])])
        with self.assertRaises(KeyError) as err:
            q.plan("D")
        self.assertEqual(err.exception.args, ("M",))
        self.assertEqual(q.plan("D", ["M"]), ["D"])


if __name__ == "__main__":
    unittest.main()
