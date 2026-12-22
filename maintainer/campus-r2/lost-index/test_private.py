import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from notice import Notices


class Checks(unittest.TestCase):
    def setUp(self):
        self.n = Notices()
        self.n.publish(8, "RED-bag red 42")
        self.n.publish(2, "Bag, red")
        self.n.publish(5, "red_hat 42")

    def through(self, step):
        n = self.n
        results = [n.search(q) for q in ("BAG red red", "red green", "！？")]
        if step >= 3:
            n.publish(8, "blue pen")
            results = [n.search(q) for q in ("bag", "42", "pen blue")]
        if step >= 4:
            n.withdraw(2)
            n.withdraw(2)
            results = n.search("red")
        return results

    def test_tokens(self):
        self.assertEqual(self.n._words[8], {"red", "bag", "42"})
        self.assertEqual(self.n._words[5], {"red", "hat", "42"})
        self.assertEqual(self.n._postings["red"], {2, 5, 8})

    def test_queries(self):
        self.assertEqual(self.through(2), [[2, 8], [], []])
        self.assertNotIn("green", self.n._postings)

    def test_replace(self):
        self.assertEqual(self.through(3), [[2], [5], [8]])

    def test_withdraw(self):
        self.assertEqual(self.through(4), [5])
        self.assertNotIn("bag", self.n._postings)

    def test_empty(self):
        self.through(4)
        self.n.publish(5, "---")
        self.assertEqual(self.n._words[5], frozenset())
        self.assertEqual(set(self.n._postings), {"blue", "pen"})
        self.assertEqual(self.n.search("42"), [])


if __name__ == "__main__":
    unittest.main()
