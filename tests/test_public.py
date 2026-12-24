"""Synthetic 12306 responses only. No DNS, network, or real sleeps."""

import asyncio
import unittest
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import patch

import httpx

from rail.models import Segment
from rail.public import PublicRail, QueryError


DAY = date(2027, 1, 3)
STATIONS = (
    "var station_names ='@bji|北京|BJP|beijing|bj|0|0357|北京|||"
    "@bjn|北京南|VNP|beijingnan|bjn|1|0357|北京|||"
    "@sha|上海|SHH|shanghai|sh|2|1310|上海|||"
    "@shq|上海虹桥|AOH|shanghaihongqiao|shhq|3|1310|上海|||"
    "@szh|苏州|SZH|suzhou|sz|4|1306|苏州|||';"
)


def train(updates=None):
    fields = [''] * 48
    fields[1:14] = [
        '预订',
        '240000000000',
        'G123',
        'BJP',
        'SHH',
        'VNP',
        'AOH',
        '23:45',
        '04:05',
        '04:20',
        'Y',
        '',
        '20270102',
    ]
    fields[30] = '有'
    for i, value in (updates or {}).items():
        fields[i] = value
    return '|'.join(fields)


def tickets(*rows, **extra):
    data = {'result': list(rows), 'map': {'VNP': '北京南', 'AOH': '上海虹桥'}}
    return httpx.Response(200, json={'status': True, 'httpstatus': 200, 'data': data, **extra})


class PublicTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 100.0
        self.requests = []
        self.responses = [
            httpx.Response(200, text=STATIONS, headers={'Set-Cookie': 'test=discard; Path=/'})
        ]
        self.in_flight = 0
        self.enterContext(patch('rail.public.monotonic', lambda: self.now))
        self.enterContext(patch('rail.public.sleep', self.advance))
        original = httpx.AsyncClient

        def client(**options):
            self.assertFalse(options['trust_env'])
            self.assertFalse(options['follow_redirects'])
            return original(transport=httpx.MockTransport(self.respond), **options)

        with patch('rail.public.httpx.AsyncClient', client):
            self.rail = PublicRail()
        self.addAsyncCleanup(self.rail.close)

    async def advance(self, seconds):
        self.assertGreaterEqual(seconds, 0)
        self.now += seconds
        await asyncio.sleep(0)

    async def respond(self, request):
        self.assertEqual(
            (request.method, request.url.scheme, request.url.host), ('GET', 'https', 'kyfw.12306.cn')
        )
        self.assertNotIn('cookie', request.headers)
        self.assertNotIn('authorization', request.headers)
        self.assertEqual(self.in_flight, 0)
        self.in_flight += 1
        self.requests.append((self.now, request.url))
        try:
            await asyncio.sleep(0)
            response = self.responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        finally:
            self.in_flight -= 1

    async def query(self, origin='北京', dest='上海'):
        return await self.rail.query(origin, dest, DAY)

    async def test_anonymous_fixed_endpoints_serialized_and_spaced(self):
        self.responses += [tickets(train()) for _ in range(3)]
        rows, _, _ = await asyncio.gather(self.query(), self.query(), self.query())
        self.assertEqual(len(rows), 1)
        self.assertIsInstance(rows[0], Segment)
        self.assertEqual([t for t, _ in self.requests], [100, 102, 104, 106])
        self.assertEqual(self.requests[0][1].path, '/otn/resources/js/framework/station_name.js')
        for _, url in self.requests[1:]:
            self.assertEqual(url.path, '/otn/leftTicket/query')
            self.assertEqual(
                dict(url.params),
                {
                    'leftTicketDTO.train_date': '2027-01-03',
                    'leftTicketDTO.from_station': 'BJP',
                    'leftTicketDTO.to_station': 'SHH',
                    'purpose_codes': 'ADULT',
                },
            )

    async def test_station_scope_and_multi_day_duration(self):
        base = train({6: 'BJP', 7: 'SHH', 10: '28:20'})
        self.responses += [tickets(train(), base) for _ in range(3)]
        both = await self.query('北京市', '上海')
        self.assertEqual([(r.origin, r.dest) for r in both], [('北京南', '上海虹桥'), ('北京', '上海')])
        self.assertEqual(both[0].depart, datetime(2027, 1, 3, 23, 45))
        self.assertEqual(both[0].arrive, datetime(2027, 1, 4, 4, 5))
        self.assertEqual(both[1].arrive, datetime(2027, 1, 5, 4, 5))
        self.assertEqual(await self.query('北京南站', '上海虹桥'), both[:1])
        self.assertEqual(self.requests[-1][1].params['leftTicketDTO.from_station'], 'VNP')
        self.assertEqual(await self.query('北京站', '上海站'), both[1:])
        for pair in [('未知地名', '上海'), ('北京', '北京站')]:
            with self.assertRaises(QueryError):
                await self.query(*pair)
        self.assertEqual(len(self.requests), 4)

    async def test_inventory_fares_and_waitlist_by_seat(self):
        self.responses.append(
            tickets(
                train(
                    {
                        21: '无',
                        23: '0',
                        24: '7',
                        25: '候补',
                        26: '无',
                        28: '候补已满',
                        29: '3',
                        30: '有',
                        31: '无',
                        32: '售罄',
                        33: '待确认',
                        37: '1',
                        38: 'M9',
                        39: 'O055300021M093300000917480000010156500031015653000',
                    }
                )
            )
        )
        items = {s.seat: (s.status, s.price, s.waitlist) for s in await self.query()}
        self.assertEqual(
            items,
            {
                '商务座': ('sold', 174800, False),
                '特等座': ('sold', None, True),
                '一等座': ('sold', 93300, False),
                '二等座': ('available', 55300, None),
                '高级软卧': ('sold', None, True),
                '软卧': ('sold', None, True),
                '动卧': ('unknown', None, None),
                '硬卧': ('sold', None, False),
                '软座': ('available', None, None),
                '硬座': ('available', 15650, None),
                '无座': ('sold', 15650, True),
            },
        )

    async def test_no_unverified_fares_or_seat_inference(self):
        self.responses += [
            tickets(
                train({3: 'G1', 12: 'O055300021', 30: '无', 31: '--', 32: '-'}),
                train({3: 'G2', 29: '无', 37: '0', 39: 'malformedO055300021'}),
                train({3: 'G3', 11: 'N', 39: 'O000000021'}),
                train({3: 'G4', 30: '无', 37: '1', 38: '?', 39: 'O055300021O044400021'}),
                train({3: 'G5', 1: '停运', 30: '无'}),
            ),
            tickets(),
        ]
        rows = await self.query()
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(s.price is None for s in rows))
        self.assertEqual(
            [(r.status, r.waitlist) for r in rows],
            [
                ('sold', None),
                ('available', None),
                ('sold', False),
                ('unknown', None),
                ('sold', None),
                ('unknown', None),
            ],
        )
        self.assertEqual(await self.query(), [])
        self.assertEqual(len(self.requests), 3)  # No per-train price requests.

    async def test_presale_explicit_date_and_no_guessed_sale_day(self):
        self.responses.append(
            tickets(
                train({1: '12月31日<br/>09:00 起售', 11: 'N', 30: '--', 35: 'OM'}),
                train({1: '2027-01-02 8:30开售', 11: 'N', 30: '无'}),
                train({1: '10:00起售', 11: 'N', 30: '*'}),
                train({1: '02月30日10:00起售', 11: 'N'}),
                train({1: '01月04日10:00起售', 11: 'N'}),
                train({1: '1月2日<br>8:05起售', 11: 'N'}),
            )
        )
        rows = await self.query()
        self.assertTrue(all(r.status == 'presale' and r.waitlist is None for r in rows))
        self.assertEqual({r.seat for r in rows[:2]}, {'一等座', '二等座'})
        self.assertEqual(
            [r.sale_at for r in rows],
            [datetime(2026, 12, 31, 9)] * 2
            + [datetime(2027, 1, 2, 8, 30), None, None, None, datetime(2027, 1, 2, 8, 5)],
        )

    async def test_limits_stop_immediately_and_back_off_across_routes(self):
        self.responses += [
            httpx.Response(429, headers={'Retry-After': '400'}),
            httpx.Response(403),
            tickets(),
            httpx.Response(429),
            tickets(),
        ]
        for seconds, count in [(400, 2), (600, 3), (300, 5)]:
            with self.assertRaisesRegex(QueryError, '限制'):
                await self.query()
            self.now += seconds - 1
            with self.assertRaisesRegex(QueryError, '退避'):
                await self.query('北京南', '苏州')
            self.assertEqual(len(self.requests), count)
            self.now += 1
            if count != 2:
                self.assertEqual(await self.query(), [])

    async def test_station_redirect_html_and_untrusted_script_not_cached(self):
        self.responses = [
            httpx.Response(302, headers={'location': 'https://example.invalid/private'}),
            httpx.Response(200, text='<html>private</html>'),
            httpx.Response(200, text=STATIONS + 'alert("private")'),
            httpx.Response(200, text=STATIONS),
            tickets(),
        ]
        for count in range(1, 4):
            with self.assertRaises(QueryError) as cm:
                await self.query()
            self.assertNotIn('private', str(cm.exception))
            with self.assertRaisesRegex(QueryError, '退避'):
                await self.query()
            self.assertEqual(len(self.requests), count)
            self.now += 3600
        self.assertEqual(await self.query(), [])
        self.assertEqual(len(self.requests), 5)

    async def test_invalid_or_blocked_payload_never_partial_or_echoed(self):
        for response in [
            httpx.Response(503, text='private'),
            httpx.Response(
                200, headers={'Retry-After': '60'}, json={'status': True, 'data': {'result': []}}
            ),
            httpx.Response(200, headers={'Content-Type': 'text/html'}, json={'private': True}),
            httpx.Response(200, text='\ufeff  <html>private</html>'),
            httpx.Response(200, content=b'\xffprivate'),
            httpx.Response(200, text='broken private json'),
            httpx.Response(200, json={'status': False, 'messages': ['验证 private']}),
            httpx.Response(200, json={'status': True, 'data': {'result': 'private'}}),
            tickets(messages=['请求频繁 private']),
            tickets(c_url='private'),
            tickets(train(), hint='需完成验证 private'),
            tickets(train({30: '请登录 private'})),
            httpx.Response(200, json={'status': True, 'data': {'result': [], 'msg': 'private'}}),
            tickets(train(), 'private'),
            tickets(train(), None),
            tickets(train({3: '<private>'})),
            tickets(train({6: 'ZZZ'})),
            tickets(train({8: '25:01'})),
            tickets(train({9: '16:02'})),
            tickets(train({10: 'xx:xx'})),
            tickets(train({30: '<b>private</b>'})),
        ]:
            with self.subTest(response=response):
                self.responses.append(response)
                with self.assertRaises(QueryError) as cm:
                    await self.query()
                self.assertNotIn('private', str(cm.exception))
                with self.assertRaisesRegex(QueryError, '退避'):
                    await self.query()
                self.now += 3600

    async def test_retry_after_http_date(self):
        later = format_datetime(datetime.now(timezone.utc) + timedelta(hours=2), usegmt=True)
        self.responses += [httpx.Response(429, headers={'Retry-After': later}), tickets()]
        with self.assertRaises(QueryError):
            await self.query()
        self.now += 7000
        with self.assertRaisesRegex(QueryError, '退避'):
            await self.query()
        self.now += 201
        self.assertEqual(await self.query(), [])

    async def test_transport_error_and_close(self):
        self.responses += [httpx.ReadTimeout('private'), tickets()]
        with self.assertRaisesRegex(QueryError, '网络') as cm:
            await self.query()
        self.assertNotIn('private', str(cm.exception))
        self.now += 29
        with self.assertRaisesRegex(QueryError, '退避'):
            await self.query()
        self.now += 1
        self.assertEqual(await self.query(), [])
        await self.rail.close()
        with self.assertRaisesRegex(QueryError, '关闭'):
            await self.query()
