from datetime import datetime
from booking import Booking, BookingService as Original


class BookingService(Original):
    def active_in(self, room_id: str, start: datetime, end: datetime) -> list[Booking]:
        if not isinstance(room_id, str) or not room_id.strip():
            raise ValueError("无效房间号")
        if not all(isinstance(t, datetime) and t.tzinfo is None for t in (start, end)):
            raise ValueError("无效时间")
        if start >= end:
            raise ValueError("无效窗口")
        return sorted(
            (b for b in self._bookings.values()
             if b.room_id == room_id.strip() and not b.cancelled
             and b.start < end and start < b.end),
            key=lambda b: b.start,
        )
