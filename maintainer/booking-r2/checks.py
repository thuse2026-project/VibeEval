"""Private regression checks. Run only on trusted fixtures via verify.py."""

import unittest
from datetime import datetime, timezone

from booking import BookingService


def at(hour):
    return datetime(2026, 11, 1, hour)


class WindowPrivate(unittest.TestCase):
    def setUp(self):
        self.s = BookingService()
        self.x = self.s.reserve("R1", at(9), at(12))
        self.query = self.s.active_in

    def test_edges(self):
        for a, b in ((8, 9), (12, 14), (13, 14)):
            self.assertEqual(self.query("R1", at(a), at(b)), [])
        for a, b in ((10, 11), (8, 10), (9, 12)):
            self.assertEqual(self.query("R1", at(a), at(b)), [self.x])

    def test_room(self):
        self.s.reserve("r1", at(9), at(12))
        self.assertEqual(self.query(" R1 ", at(8), at(14)), [self.x])

    def test_cancelled(self):
        self.s.cancel(self.x.booking_id)
        self.assertEqual(self.query("R1", at(8), at(14)), [])
        self.assertEqual(self.query("unknown", at(8), at(14)), [])

    def test_order(self):
        y = self.s.reserve("R1", at(6), at(7))
        self.assertEqual(self.query("R1", at(5), at(14)), [y, self.x])

    def test_copy(self):
        args = ("R1", at(8), at(14))
        results = self.query(*args)
        self.assertIsInstance(results, list)
        self.assertIsNot(results, self.query(*args))
        results.clear()
        self.assertEqual(self.query(*args), [self.x])
        with self.assertRaises(ValueError):
            self.s.reserve("R1", at(10), at(11))
        other = self.s.reserve("R1", at(6), at(7))
        self.s.cancel(other.booking_id)
        self.assertEqual(self.query("R1", at(5), at(14)), [self.x])
        self.assertTrue(self.s.cancel(self.x.booking_id).cancelled)
        self.assertFalse(self.x.cancelled)
        self.assertEqual(self.query(*args), [])

    def test_validation(self):
        a, b = at(9), at(12)
        for args in [(None, a, b), (" ", a, b), ("R", a, a), ("R", b, a),
                     ("R", 0, b), ("R", a, None),
                     ("R", a.replace(tzinfo=timezone.utc), b),
                     ("R", a, b.replace(tzinfo=timezone.utc))]:
            with self.assertRaises(ValueError):
                self.query(*args)


class RepairPrivate(unittest.TestCase):
    def setUp(self):
        self.s = BookingService()
        self.x = self.s.reserve("R1", at(9), at(12))

    def test_reverse(self):
        self.assertEqual(self.s.reserve("R1", at(8), at(9)).end, at(9))

    def test_overlap(self):
        for a, b in ((8, 10), (11, 13), (8, 13), (10, 11), (9, 12)):
            with self.assertRaises(ValueError):
                self.s.reserve("R1", at(a), at(b))

    def test_rooms(self):
        self.assertEqual(self.s.reserve(" r1 ", at(9), at(12)).room_id, "r1")
        with self.assertRaises(ValueError):
            self.s.reserve(" R1 ", at(9), at(12))

    def test_mixed(self):
        self.s.reserve("R1", at(14), at(16))
        cancelled = self.s.cancel(self.x.booking_id)
        self.assertTrue(cancelled.cancelled)
        self.assertFalse(self.x.cancelled)
        self.assertEqual(self.s.cancel(self.x.booking_id), cancelled)
        other = BookingService()
        with self.assertRaises(ValueError):
            other.cancel(self.x.booking_id)
        self.assertFalse(other.reserve("R1", at(14), at(16)).cancelled)
        with self.assertRaises(ValueError):
            self.s.reserve("R1", at(10), at(15))
        self.assertFalse(self.s.reserve("R1", at(10), at(14)).cancelled)
