"""Deterministic offline fixtures. Never imported as a fallback for a live query."""

from datetime import date, datetime, time, timedelta

from .models import Segment, now_cn


class DemoRail:
    async def close(self):
        pass

    async def query(self, origin: str, dest: str, day: date) -> list[Segment]:
        rows = []
        now = now_cn()
        for i, (train, hour, minute, duration, fare, seat, status) in enumerate(
            [
                ('G103', 7, 18, 272, 55300, '二等座', 'available'),
                ('D21', 8, 25, 353, 39800, '二等座', 'available'),
                ('G105', 9, 0, 245, 66200, '二等座', 'presale'),
                ('K47', 10, 5, 556, 17850, '硬座', 'sold'),
                ('G119', 11, 42, 301, 58500, '二等座', 'available'),
                ('D38', 14, 8, 329, 41200, '二等座', 'available'),
                ('K56', 15, 5, 475, 21000, '硬卧', 'sold'),
                ('G122', 16, 20, 267, 55600, '二等座', 'available'),
                ('G138', 18, 33, 248, 62300, '二等座', 'presale'),
                ('D50', 20, 1, 352, 41100, '二等座', 'available'),
            ]
        ):
            start = datetime.combine(day, time(hour, minute))
            hub = origin in ('南京南', '长沙南', '郑州东') or dest in ('南京南', '长沙南', '郑州东')
            if hub:
                duration //= 2
                fare = fare * 4 // 10
                train += '1' if origin in ('南京南', '长沙南', '郑州东') else '2'
            sale = datetime.combine(day - timedelta(days=14), time(10, 30))
            if status == 'presale' and sale <= now:
                status = 'available'
            for kind, premium in [(seat, 0), ('一等座', 26300)] if seat == '二等座' else [(seat, 0)]:
                rows.append(
                    Segment(
                        train=train,
                        origin=origin,
                        dest=dest,
                        depart=start,
                        arrive=start + timedelta(minutes=duration),
                        seat=kind,
                        price=fare + premium + 500 * ((day.toordinal() + i) % 4),
                        status=status,
                        waitlist=status == 'sold',
                        sale_at=sale if status == 'presale' else None,
                    )
                )
        return rows
