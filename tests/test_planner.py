import unittest
from datetime import datetime, timedelta

from rail.models import Criteria, Segment, Window
from rail.planner import plan, routes


NOW = datetime(2027, 1, 1, 9)
DAY = NOW.date() + timedelta(days=3)


def journey(**kwargs):
    return Criteria(
        origin='北京南',
        dest='上海虹桥',
        out=Window(day=DAY, start='08:00', end='10:00', offset=1),
        back=Window(day=DAY, start='13:00', end='19:00'),
        **kwargs,
    )


def seg(train, hour, price, reverse=False, **kwargs):
    a, b = ('上海虹桥', '北京南') if reverse else ('北京南', '上海虹桥')
    dt = datetime.combine(DAY, datetime.min.time()) + timedelta(hours=hour)
    values = dict(
        train=train,
        origin=a,
        dest=b,
        depart=dt,
        arrive=dt + timedelta(hours=5),
        price=price,
        seat='二等座',
        status='available',
    )
    return Segment(**{**values, **kwargs})


def board(*segments):
    rows = {}
    for s in segments:
        rows.setdefault((s.origin, s.dest, s.depart.date()), []).append(s)
    return rows


class PlannerTests(unittest.TestCase):
    def test_nearest_direct_first_then_hubs(self):
        keys = routes(journey(transfers=True, hubs=['南京南']), NOW.date())
        self.assertEqual(keys[:2], [('北京南', '上海虹桥', DAY), ('上海虹桥', '北京南', DAY)])
        self.assertEqual([r[2] for r in keys[2:4]], [DAY - timedelta(days=1), DAY + timedelta(days=1)])
        self.assertTrue(all('南京南' in route for route in keys[4:]))
        self.assertEqual(len(keys), len(set(keys)))

    def test_conflict_unknown_fare_and_ranking(self):
        data = board(
            seg('G1', 10, 35001),
            seg('G2', 9, 36000),
            seg('G3', 8, None),
            seg('D1', 13, 900, True),
            seg('G4', 17, 8000, True),
        )
        choices = plan(journey(), data, NOW)['round']
        self.assertEqual([r['price'] for r in choices], [43001, 44000, None])
        self.assertEqual([r['label'] for r in choices], ['主选方案', '备选方案', '待核价'])
        self.assertEqual(choices[0]['duration'], 600)

    def test_time_window_and_train_filters(self):
        data = board(
            seg('G1', 7, 3000),
            seg('D2', 8, 5000),
            seg('K3', 9, 4000, seat='硬座'),
            seg('G4', 10, 8000),
            seg('D5', 11.25, 500),
            seg('G6', 9, 10, status='sold', waitlist=True),
        )
        c = journey(types=['G', 'D'], seats=['二等座'], latest='14:00', waitlist=False)
        self.assertEqual([r['price'] for r in plan(c, data, NOW)['out']], [3000, 5000])
        self.assertEqual(plan(journey(flex=0, trains=['G1']), data, NOW)['out'], [])
        self.assertEqual(plan(journey(), data, NOW)['out'][0]['label'], '候补方案')

    def test_transfer_connection_and_station(self):
        first = seg('D1', 8, 2000, dest='南京南')
        short = seg('G2', 13.25, 1100, origin='南京南')
        good = seg('G3', 14, 1200, origin='南京南')
        other_station = seg('G4', 14, 10, origin='南京')
        late = seg('G5', 18, 50, origin='南京南')
        data = board(first, short, good, late, seg('G6', 9, 5000))
        data[('南京南', '上海虹桥', DAY)].append(other_station)
        opts = plan(journey(transfers=True, hubs=['南京南']), data, NOW)['out']
        self.assertEqual([o['price'] for o in opts], [3200, 5000])
        self.assertEqual(opts[0]['legs']['out']['layover'], 60)
        self.assertEqual(opts[0]['transfers'], 1)

    def test_same_period_and_station(self):
        data = board(seg('G1', 8, 10), seg('G2', 14, 20, True))
        self.assertEqual(plan(journey(same_period=True), data, NOW)['round'], [])
        data['上海虹桥', '北京南', DAY][0].origin = '上海南'
        self.assertEqual(plan(journey(same_station=True), data, NOW)['round'], [])

    def test_cheap_standby_does_not_crowd_out_primary(self):
        sold = [seg(f'K{i}', 9, 100 + i, status='sold', waitlist=True) for i in range(45)]
        data = board(*sold, seg('G10', 8, 300), seg('D10', 16, 200, True))
        choices = plan(journey(), data, NOW)
        for group in ('out', 'round'):
            self.assertEqual(len(choices[group]), 36)
            self.assertEqual(choices[group][0]['label'], '候补方案')
            self.assertEqual(choices[group][-1]['label'], '主选方案')
        self.assertEqual(choices['round'][-1]['price'], 500)

    def test_previous_day_cheap_train_and_nonoverlap(self):
        data = board(seg('G1', -15, 99), seg('G2', 8, 100), seg('G3', 15, 200, True), seg('G4', 32, 50))
        options = plan(journey(), data, NOW)
        self.assertEqual(options['out'][0]['price'], 50)
        self.assertEqual(options['round'][0]['price'], 299)
