import tempfile
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from rail import alerts, push
from rail.engine import Engine
from rail.models import Criteria, Segment, now_cn
from rail.planner import plan
from rail.public import QueryError
from rail.store import Store


def segment(reverse=False, **kwargs):
    start = now_cn() + timedelta(days=12 if reverse else 8)
    defaults = dict(
        train='G1',
        origin='上海' if reverse else '北京',
        dest='北京' if reverse else '上海',
        depart=start,
        arrive=start + timedelta(hours=4),
        status='sold',
        price=10000,
        waitlist=False,
        seat='二等座',
    )
    return Segment(**{**defaults, **kwargs})


def task(uid='one'):
    return dict(
        id=uid,
        owner='测试',
        criteria={'waitlist': True},
        selected={},
        pending={},
        state={},
        channel='ntfy',
        push_key='test-only',
        enabled=True,
        cheaper=False,
    )


class AlertTests(unittest.TestCase):
    def test_sale_stages_even_when_poll_is_slow(self):
        t, sale = task(), now_cn() + timedelta(hours=1)
        row = segment(status='presale', sale_at=sale).model_dump(mode='json')
        t['selected'] = {'out': [row]}
        self.assertFalse(alerts.sale_events(t, sale - timedelta(seconds=901)))
        for secs, label in [(900, '15 分钟'), (60, '1 分钟'), (0, '现在开售')]:
            now = sale - timedelta(seconds=secs)
            self.assertTrue(alerts.sale_events(t, now))
            title, detail = alerts.summary(t['pending'])
            self.assertIn(label, title)
            for field in ('仅去程', 'G1', '二等座', '¥100', '起售'):
                self.assertIn(field, title + detail)
            alerts.acknowledge(t, dict(t['pending']), now)
            self.assertFalse(alerts.sale_events(t, now))
            self.assertFalse(t['pending'])

    def test_cooldown_direction_and_waitlist(self):
        t, now = task(), now_cn()
        s = segment()
        alerts.observe(t, 'out', s, now)
        s.status = 'available'
        alerts.observe(t, 'out', s, now)
        alerts.acknowledge(t, dict(t['pending']), now)
        s.status = 'sold'
        alerts.observe(t, 'out', s, now)
        s.status = 'available'
        self.assertIn('冷却中', alerts.observe(t, 'out', s, now))
        self.assertFalse(t['pending'])
        alerts.observe(t, 'back', s, now)
        self.assertIn('仅返程', alerts.summary(t['pending'])[0])
        alerts.acknowledge(t, dict(t['pending']), now)
        s.status, s.waitlist = 'sold', True
        alerts.observe(t, 'out', s, now)
        self.assertIn('候补状态变化', alerts.summary(t['pending'])[0])
        alerts.acknowledge(t, dict(t['pending']), now)
        s.status = 'available'
        alerts.observe(t, 'out', s, now + timedelta(minutes=13))
        self.assertTrue(t['pending'])

    def test_lower_price_is_strict_never_switches(self):
        t = task()
        s = segment(status='available')
        t['selected'] = {'out': [s.model_dump(mode='json')]}
        w = dict(day=s.depart.date(), start='00:00', end='23:59')
        c = Criteria(origin='北京', dest='上海', out=w, back=w)
        cheap = s.model_copy(update={'train': 'D2', 'price': 9999})
        choices = plan(c, {('北京', '上海', s.depart.date()): [s, cheap]}, now_cn())['out']
        alerts.lower_price(t, choices, now_cn())
        self.assertIn('发现更低方案', alerts.summary(t['pending'])[0])
        self.assertEqual(t['selected']['out'][0]['train'], 'G1')
        t['pending'].clear()
        alerts.lower_price(t, choices, now_cn())
        self.assertFalse(t['pending'])


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.file = Path(self.folder.name) / 'test.sqlite3'
        self.db = Store(self.file)
        self.provider = AsyncMock()
        self.engine = Engine(self.db, self.provider)
        self.t = task()
        self.out, self.back = segment(), segment(True)
        self.selected = {
            'out': [self.out.model_dump(mode='json')],
            'back': [self.back.model_dump(mode='json')],
        }
        self.engine.activate(self.t, deepcopy(self.selected), now_cn())

    async def asyncTearDown(self):
        await self.engine.close()
        self.db.close()
        self.folder.cleanup()

    async def test_shared_round_and_one_merged_message_survive_restart(self):
        friend = task('two')
        self.engine.activate(friend, deepcopy(self.selected), now_cn())
        self.out.status = self.back.status = 'available'
        self.provider.query.side_effect = [[self.out], [self.back]]
        await self.engine.poll()
        self.assertEqual(self.provider.query.await_count, 2)
        self.assertEqual(len(friend['pending']), 2)
        with patch.object(push, 'send', new_callable=AsyncMock) as sender:
            await self.engine.flush(self.t, now_cn())
            self.assertEqual(sender.await_count, 1)
            title, detail = sender.await_args.args[-2:]
            self.assertIn('往返组合', title)
            self.assertIn('去程', detail)
            self.assertIn('返程', detail)
            self.db.close()
            self.engine.db = self.db = Store(self.file)
            await self.engine.poll()
            await self.engine.flush(self.db.tasks['one'], now_cn())
            self.assertEqual(sender.await_count, 1)
            self.assertEqual(len(self.db.tasks['two']['pending']), 2)

    async def test_failure_and_missing_data_preserve_state(self):
        self.provider.query.side_effect = [QueryError('公开查询不可用'), []]
        await self.engine.poll()
        self.assertEqual(self.t['selected'], self.selected)
        self.assertIn('公开查询不可用', self.t['last_error'])
        self.assertFalse(self.t['pending'])
        self.assertTrue(any(r['level'] == 'warn' for r in self.db.logs()))

    async def test_retry_failed_push_without_committing_cooldown(self):
        now = now_cn()
        self.out.status = 'available'
        alerts.observe(self.t, 'out', self.out, now)
        with patch.object(push, 'send', new_callable=AsyncMock) as sender:
            sender.side_effect = [push.PushError('未受理'), None]
            await self.engine.flush(self.t, now)
            self.assertTrue(self.t['pending'])
            await self.engine.flush(self.t, now)
            self.assertEqual(sender.await_count, 1)
            await self.engine.flush(self.t, now + timedelta(seconds=61))
            self.assertFalse(self.t['pending'])
            self.assertEqual(sender.await_count, 2)

    async def test_switching_return_preserves_outbound_cooldown(self):
        now = now_cn()
        self.out.status = self.back.status = 'available'
        selection = {'out': [self.out.model_dump(mode='json')], 'back': [self.back.model_dump(mode='json')]}
        self.engine.activate(self.t, selection, now)
        alerts.acknowledge(self.t, dict(self.t['pending']), now)
        newer = deepcopy(selection)
        newer['back'][0]['train'] = 'G2'
        self.engine.activate(self.t, newer, now + timedelta(seconds=2))
        self.assertEqual(len(self.t['pending']), 1)
        self.assertIn('仅返程', alerts.summary(self.t['pending'])[0])

    async def test_sale_and_availability_on_same_tick(self):
        sale = now_cn() + timedelta(minutes=16)
        presale = self.out.model_copy(update={'status': 'presale', 'sale_at': sale})
        self.engine.activate(self.t, {'out': [presale.model_dump(mode='json')]}, now_cn())
        self.out.status = 'available'
        route = self.out.origin, self.out.dest, self.out.depart.date()
        self.engine.update_status(self.t, {('out', 0): route}, {route: [self.out]}, {}, sale)
        title, _ = alerts.summary(self.t['pending'])
        self.assertIn('现在开售', title)
        self.assertIn('目标方案有票', title)

    async def test_partial_transfer_is_not_a_complete_journey(self):
        first = segment(dest='南京', status='available')
        second = segment(
            train='D26',
            origin='南京',
            depart=first.arrive + timedelta(minutes=60),
            arrive=first.arrive + timedelta(hours=3),
        )
        rows = [s.model_dump(mode='json') for s in (first, second)]
        self.engine.activate(self.t, {'out': rows}, now_cn())
        title, detail = alerts.summary(self.t['pending'])
        self.assertIn('部分区段', title)
        self.assertIn('售罄', detail)
        self.assertNotIn('目标方案有票', title)
        alerts.acknowledge(self.t, dict(self.t['pending']), now_cn())
        route = second.origin, second.dest, second.depart.date()
        second.status = 'available'
        self.engine.update_status(self.t, {('out', 1): route}, {route: [second]}, {}, now_cn())
        title, detail = alerts.summary(self.t['pending'])
        self.assertIn('目标方案有票', title)
        self.assertIn('D26', detail)
        self.assertIn('G1', detail)

    async def test_paused_tasks_not_polled(self):
        self.t['enabled'] = False
        await self.engine.poll()
        self.provider.query.assert_not_awaited()
