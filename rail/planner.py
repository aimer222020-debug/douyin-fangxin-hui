"""Pure journey planning, independent of the public data adapter and scheduler."""

from collections import defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
from itertools import chain
from typing import NamedTuple

from .models import Criteria, DIRECTIONS, Segment, Window

Route = tuple[str, str, date]
Board = dict[Route, list[Segment]]
LIMIT = 36
INF = 10**12


def hubs(c: Criteria) -> list[str]:
    if not c.transfers:
        return []
    if c.hubs:
        return list(dict.fromkeys(c.hubs))
    cities = c.origin + c.dest
    if any(s in cities for s in ('广州', '深圳', '桂林', '南宁')):
        stations = ['长沙南', '武汉']
    elif any(s in cities for s in ('上海', '杭州', '苏州', '宁波')):
        stations = ['南京南', '杭州东']
    else:
        stations = ['郑州东', '武汉']
    return [s for s in stations if s[:2] not in cities]


def nearby(window: Window, today: date):
    for distance in range(window.offset + 1):
        for delta in [-distance, distance] if distance else [0]:
            day = window.day + timedelta(days=delta)
            if day >= today:
                yield day


def routes(c: Criteria, today: date, directions=DIRECTIONS) -> list[Route]:
    direct = []
    for name in directions:
        a, b = (c.origin, c.dest) if name == 'out' else (c.dest, c.origin)
        direct.extend((a, b, d) for d in nearby(getattr(c, name), today))
    direct.sort(key=lambda r: abs((r[2] - (c.out.day if r[0] == c.origin else c.back.day)).days))
    via = [link for a, b, d in direct for hub in hubs(c) for link in ((a, hub, d), (hub, b, d))]
    return list(dict.fromkeys(direct + via))


def minutes(t: str) -> int:
    h, m = t.split(':')
    return int(h) * 60 + int(m)


def allowed(s: Segment, c: Criteria, now: datetime) -> bool:
    train_type = 'G' if s.train.startswith('G') else 'D' if s.train.startswith(('D', 'C')) else 'K'
    return (
        s.arrive > s.depart > now
        and (not c.seats or s.seat in c.seats)
        and (not c.types or train_type in c.types)
        and (not c.trains or s.train in c.trains)
    )


def total(values) -> int | None:
    amounts = list(values)
    return None if any(v is None for v in amounts) else sum(amounts)


class Leg(NamedTuple):
    parts: tuple[Segment, ...]
    fare: int | None
    deviation: int
    duration: int
    wait: int
    standby: bool

    @property
    def rank(self):
        return (
            self.fare if self.fare is not None else INF,
            self.deviation,
            len(self.parts) - 1,
            self.duration,
            self.wait,
            self.parts[0].depart,
        )


def one_way(c: Criteria, direction: str, data: Board, now: datetime) -> list[Leg]:
    w = getattr(c, direction)
    a, b = (c.origin, c.dest) if direction == 'out' else (c.dest, c.origin)
    start, end = minutes(w.start), minutes(w.end)
    seen = set()
    options = []

    def add(parts, wait=0):
        first, last = parts[0], parts[-1]
        depart = first.depart.hour * 60 + first.depart.minute
        outside = max(0, start - depart, depart - end)
        if outside > c.flex or last.arrive.strftime('%H:%M') > c.latest:
            return
        sold = [p for p in parts if p.status == 'sold']
        if sold and not c.waitlist and any(p.waitlist is True for p in sold):
            return
        key = tuple(p.identity for p in parts)
        if key in seen:
            return
        seen.add(key)
        deviation = (
            abs((first.depart.date() - w.day).days) * 1440 + outside * 2 + abs(depart - (start + end) // 2)
        )
        length = int((last.arrive - first.depart).total_seconds() // 60)
        options.append(
            Leg(
                parts,
                total(p.price for p in parts),
                deviation,
                length,
                wait,
                bool(sold) and all(p.waitlist is True for p in sold),
            )
        )

    for day in nearby(w, now.date()):
        for s in data.get((a, b, day), []):
            if allowed(s, c, now):
                add((s,))
        for hub in hubs(c):
            onward = defaultdict(list)
            for s in data.get((hub, b, day), []):
                if allowed(s, c, now):
                    onward[s.origin].append(s)
            for s in data.get((a, hub, day), []):
                if not allowed(s, c, now):
                    continue
                for t in onward[s.dest]:
                    wait = int((t.depart - s.arrive).total_seconds() // 60)
                    if s.train != t.train and c.min_transfer <= wait <= 240:
                        add((s, t), wait)
    return sorted(options, key=lambda x: x.rank)


def compatible(c, out: Leg, back: Leg):
    if back.parts[0].depart < out.parts[-1].arrive + timedelta(minutes=c.min_transfer):
        return False
    if c.same_station and (
        out.parts[0].origin != back.parts[-1].dest or out.parts[-1].dest != back.parts[0].origin
    ):
        return False
    if c.same_period and out.parts[0].depart.hour // 6 != back.parts[0].depart.hour // 6:
        return False
    return True


def pairs(c: Criteria, outbound: list[Leg], inbound: list[Leg]):
    # Walk the price-sorted rows. An incompatible early return must never hide
    # a later valid connection. Prune only strictly higher prices, not ties.
    best = []
    worst_price = INF
    for a in outbound:
        if not inbound or min(INF, a.rank[0] + inbound[0].rank[0]) > worst_price:
            break
        accepted = 0
        for b in inbound:
            fare = min(INF, a.rank[0] + b.rank[0])
            if fare > worst_price:
                break
            if not compatible(c, a, b):
                continue
            key = (
                fare,
                a.deviation + b.deviation,
                len(a.parts) + len(b.parts),
                a.duration + b.duration,
                a.wait + b.wait,
            )
            best.append((key, a, b))
            accepted += 1
            if accepted >= LIMIT:
                break
        if len(best) >= LIMIT:
            best.sort(key=lambda p: p[0])
            del best[LIMIT:]
            worst_price = best[-1][0][0]
    return [(a, b) for _, a, b in sorted(best, key=lambda p: p[0])]


def present(choices):
    results = []
    primary = False
    for mapping in choices:
        segments = list(chain.from_iterable(l.parts for l in mapping.values()))
        identifier = '|'.join(mapping) + '|' + '|'.join(s.identity for s in segments)
        fare = total(s.price for s in segments)
        count = len(segments) - len(mapping)
        standby = any(l.standby for l in mapping.values())
        unavailable = any(s.status in ('sold', 'unknown') for s in segments)
        if fare is None:
            label, why = '待核价', '公开信息缺少票价，未计入最低价'
        elif standby:
            label, why = '候补方案', '有区段已售罄，可到 12306 查看候补'
        elif unavailable:
            label, why = '备选方案', '可关注余票变化，暂不能确认有票'
        elif not primary:
            label, why = '主选方案', '符合条件的有票或待售方案中价格最低'
            primary = True
        else:
            label, why = '备选方案', '在可接受的出行时间范围内'
        results.append(
            {
                'id': sha256(identifier.encode()).hexdigest()[:20],
                'label': label,
                'price': fare,
                'duration': sum(l.duration for l in mapping.values()),
                'transfers': count,
                'reason': why + ('，同站换乘' if count else '，全程直达'),
                'legs': {
                    k: {
                        'segments': [p.model_dump(mode='json') for p in v.parts],
                        'price': v.fare,
                        'duration': v.duration,
                        'layover': v.wait,
                    }
                    for k, v in mapping.items()
                },
            }
        )
    return results


def bookable(leg: Leg) -> bool:
    return leg.fare is not None and all(s.status in ('available', 'presale') for s in leg.parts)


def plan(c: Criteria, data: Board, now: datetime, directions=DIRECTIONS):
    legs = {k: one_way(c, k, data, now) for k in directions}
    result = {}
    # A screen full of cheaper sold-out options must not hide the cheapest
    # bookable choice, either in the UI or in background fare comparisons.
    for direction, rows in legs.items():
        shortlist = rows[:LIMIT]
        if not any(map(bookable, shortlist)):
            primary = next(filter(bookable, rows[LIMIT:]), None)
            if primary:
                shortlist[-1] = primary
        result[direction] = present([{direction: leg} for leg in shortlist])
    if len(legs) == 2:
        combos = pairs(c, legs['out'], legs['back'])
        if len(combos) == LIMIT and not any(bookable(a) and bookable(b) for a, b in combos):
            available = pairs(c, list(filter(bookable, legs['out'])), list(filter(bookable, legs['back'])))
            if available:
                combos[-1] = available[0]
        result['round'] = present([{'out': a, 'back': b} for a, b in combos])
    return result
