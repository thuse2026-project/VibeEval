import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from meter import Reading, usage


class Public(unittest.TestCase):
    def test_machine(self):
        self.assertEqual(usage([Reading("A", 10), Reading("B", 4)]), {"A": 10, "B": 4})

    def test_reset(self):
        self.assertEqual(usage([Reading("A", 10), Reading("A", 3)]), {"A": 13})


if __name__ == "__main__":
    unittest.main()
