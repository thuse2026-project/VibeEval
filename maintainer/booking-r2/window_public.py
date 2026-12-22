import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from booking import BookingService


def at(hour):
    return datetime(2026, 11, 1, hour)


class WindowPublic(unittest.TestCase):
    def test_crossing(self):
        service = BookingService()
        first = service.reserve("R1", at(9), at(11))
        service.reserve("R1", at(13), at(14))
        self.assertEqual(service.active_in("R1", at(10), at(13)), [first])
