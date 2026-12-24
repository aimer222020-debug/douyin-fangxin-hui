"""One query lane for manual searches and polling; independent reminder clock."""

import asyncio
import random
from copy import deepcopy
from datetime import datetime, timedelta
from time import monotonic

from . import alerts, push
from .models import Criteria, Segment, now_cn
from .planner import plan, routes
from .public import QueryError


def selected_routes(task, now):
    found = {}
    for direction, segments in task['selected'].items():
        for i, row in enumerate(segments):
            s = Segment.model_validate(row)
            if s.depart <= now:
                continue
            if s.sale_at and s.sale_at > now + timedelta(minutes=15) and s.status == 'presale':
                continue
            found[direction, i] = (s.origin, s.dest, s.depart.date())
    return found


class Engine:
    def __init__(self, store, provider, demo=False):
        self.db = store
        self.provider = provider
        self.demo = demo
        self.cache = {}
        self.lane = asyncio.Lock()
        self.push_lane = asyncio.Lock()
        self.searches = {}
        self.jobs = set()
        self.next_round = None
        self.last_round = None
        self.wake = asyncio.Event()
        self.tested = {}

    def spawn(self, coroutine):
        job = asyncio.create_task(coroutine)
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)

    def start(self):
        self.spawn(self.poll_loop())
        self.spawn(self.alert_loop())

    async def close(self):
        jobs = list(self.jobs)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await self.provider.close()

    def current(self, task):
        return self.db.tasks.get(task['id']) is task

    async def fetch(self, route, ttl=30):
        async with self.lane:
            last, rows, error = self.cache.get(route, (-1e12, [], ''))
            if monotonic() - last < (30 if error else ttl):
                return rows, error
            try:
                rows = await self.provider.query(*route)
                error = ''
            except QueryError as exc:
                rows, error = [], str(exc)
            except Exception as exc:
                rows, error = [], '查询异常：' + type(exc).__name__
            if error:
                self.db.log(
                    f'{route[0]} → {route[1]} {route[2]}：{error}；不覆盖原状态，后续轮次重试', level='warn'
                )
            self.cache[route] = monotonic(), rows, error
            if len(self.cache) > 256:
                del self.cache[min(self.cache, key=lambda k: self.cache[k][0])]
            return rows, error

    def start_search(self, task):
        key = task['id']
        if self.searches.get(key, {}).get('running'):
            return
        todo = routes(Criteria.model_validate(task['criteria']), now_cn().date())
        job = dict(running=True, done=0, total=len(todo), errors=[], results={}, at=None)
        self.searches[key] = job
        self.spawn(self.search(task, job, todo))

    async def search(self, task, job, todo):
        data = {}
        try:
            for route in todo:
                if self.searches.get(task['id']) is not job:
                    return
                rows, error = await self.fetch(route)
                if error:
                    if error not in job['errors']:
                        job['errors'].append(error)
                else:
                    data[route] = rows
                job['done'] += 1
            job['results'] = await asyncio.to_thread(
                plan, Criteria.model_validate(task['criteria']), data, now_cn()
            )
            if any(s.price is None for rows in data.values() for s in rows):
                job['errors'].append('部分公开票价缺失，待核价选项不参与最低价比较。')
            if not any(data.values()) and not job['errors']:
                job['errors'].append('所选日期暂无公开班次，可能尚未公布。可按官方信息手动登记。')
            self.db.log(
                f"比价结束：完成 {job['done']} 组查询，{len(job['results']['round'])} 个往返组合", task
            )
        except Exception as exc:
            job['errors'].append('比价失败，请稍后重试')
            self.db.log('比价失败：' + type(exc).__name__, task, 'warn')
        finally:
            job.update(running=False, at=now_cn().isoformat())

    def activate(self, task, selected, now):
        # Changing just the return choice must not re-send the outbound alerts.
        keep = {alerts.target(d, Segment.model_validate(s)) for d, rows in selected.items() for s in rows}
        memo = {name: state for name, state in task['state'].items() if name in keep}
        pending = {key: event for key, event in task['pending'].items() if key.partition(':')[2] in keep}
        task.update(
            enabled=True, selected=selected, state=memo, pending=pending, last_check=None, last_error=''
        )
        for k in ('best', 'retry', 'next_compare'):
            task.pop(k, None)
        for direction, segments in selected.items():
            for row in segments:
                alerts.observe(task, direction, Segment.model_validate(row), now)
        alerts.transfer_details(task)
        alerts.sale_events(task, now)
        self.db.save(task)
        self.db.log('已选择目标并开始监控', task)
        self.wake.set()

    def update_status(self, task, targets, board, errors, now):
        # A query can finish just as the sale opens. Capture the final clock
        # event before the on-sale row replaces the advertised sale time.
        alerts.sale_events(task, now)
        missing = False
        for (direction, i), route in targets.items():
            if route not in board:
                continue
            row = task['selected'][direction][i]
            old = Segment.model_validate(row)
            new = next((s for s in board[route] if s.identity == old.identity), None)
            if new is None:
                missing = True
                continue
            if new.price is None:
                new = new.model_copy(update={'price': old.price})
            if not new.sale_at and old.sale_at and new.status in ('unknown', 'presale'):
                new = new.model_copy(update={'sale_at': old.sale_at})
            row.update(new.model_dump(mode='json'))
            message = alerts.observe(task, direction, new, now)
            if message:
                self.db.log(message, task)
        alerts.transfer_details(task)
        if targets:
            task['last_check'] = now.isoformat()
            task['last_error'] = next(
                (errors[r] for r in targets.values() if r in errors),
                '未匹配到目标车次或席别，保留上次信息' if missing else '',
            )
        self.db.save(task)

    async def poll(self):
        now = now_cn()
        active = [t for t in self.db.tasks.values() if t['enabled']]
        work = [(t, selected_routes(t, now)) for t in active]
        board, errors = {}, {}
        for task, targets in work:
            if not self.current(task) or not task['enabled']:
                continue
            for route in targets.values():
                if route in board or route in errors:
                    continue
                rows, error = await self.fetch(route)
                if error:
                    errors[route] = error
                else:
                    board[route] = rows
            if self.current(task) and task['enabled']:
                self.update_status(task, targets, board, errors, now_cn())
        # Reuse the primary queries. Rotate through only a small number of extra
        # routes per round; do not make a full date sweep for every friend's task.
        extra = 4
        for task, targets in work:
            if not self.current(task) or not task['enabled']:
                continue
            if all(
                datetime.fromisoformat(s['depart']) <= now
                for rows in task['selected'].values()
                for s in rows
            ):
                task['enabled'] = False
                task['pending'] = {}
                self.db.save(task)
                self.db.log('行程已出发，自动停止监控', task)
                continue
            if not task['cheaper'] or not targets:
                continue
            if task.get('next_compare', '') > now.isoformat():
                continue
            c = Criteria.model_validate(task['criteria'])
            directions = list(task['selected'])
            todo = routes(c, now.date(), directions)
            complete = True
            for route in todo:
                if route in board or route in errors:
                    continue
                cache = self.cache.get(route)
                if not cache or monotonic() - cache[0] >= 600:
                    if not extra:
                        complete = False
                        break
                    extra -= 1
                rows, error = await self.fetch(route, ttl=600)
                if not self.current(task) or not task['enabled']:
                    break
                if not error:
                    board[route] = rows
                else:
                    errors[route] = error
            if not self.current(task) or not task['enabled']:
                continue
            options = await asyncio.to_thread(plan, c, board, now_cn(), directions)
            if not self.current(task) or not task['enabled']:
                continue
            key = 'round' if len(directions) == 2 else directions[0]
            alerts.lower_price(task, options[key], now_cn())
            if complete:
                task['next_compare'] = (now + timedelta(minutes=10)).isoformat()
            self.db.save(task)
        self.last_round = now_cn().isoformat()

    async def poll_loop(self):
        while True:
            self.wake.clear()
            try:
                await self.poll()
            except Exception as exc:
                self.db.log('监控轮次异常，将重试：' + type(exc).__name__, level='warn')
            delay = random.randint(30, 60)
            self.next_round = (now_cn() + timedelta(seconds=delay)).isoformat()
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=delay)
            except TimeoutError:
                pass

    async def deliver(self, task, title, body):
        if self.demo:
            return
        if not task['push_key']:
            raise push.PushError('请先配置通知密钥')
        async with self.push_lane:
            if not self.current(task):
                raise push.PushError('任务已更改，请重试')
            await push.send(task['channel'], task['push_key'], title, body)

    async def test_push(self, task):
        try:
            await self.deliver(task, '归程 · 测试推送', '手机通知接入测试。收到这条消息即表示通道可用。')
            result = '演示模拟，未发送' if self.demo else '服务商已受理，请检查手机'
            ok = True
        except push.PushError as exc:
            result, ok = str(exc), False
        if self.current(task):
            task['test'] = dict(at=now_cn().isoformat(), ok=ok, result=result)
            self.db.save(task)
            self.db.log('测试推送：' + result, task, 'info' if ok else 'warn')
        return dict(ok=ok, result=result)

    async def flush(self, task, now):
        if alerts.sale_events(task, now):
            task.pop('retry', None)
            self.db.save(task)
        if not task['pending'] or task.get('retry', '') > now.isoformat():
            return
        batch = deepcopy(task['pending'])
        title, body = alerts.summary(batch)
        try:
            await self.deliver(task, title, body)
        except push.PushError as exc:
            if self.current(task):
                self.db.log('推送失败，60 秒后重试：' + str(exc), task, 'warn')
                task['retry'] = (now + timedelta(seconds=60)).isoformat()
                self.db.save(task)
        else:
            if self.current(task):
                alerts.acknowledge(task, batch, now_cn())
                self.db.log(('演示模拟：' if self.demo else '推送已受理：') + title, task)
                task.pop('retry', None)
                self.db.save(task)

    async def alert_loop(self):
        while True:
            for task in list(self.db.tasks.values()):
                if task['enabled'] and self.current(task):
                    try:
                        await self.flush(task, now_cn())
                    except Exception as exc:
                        self.db.log('提醒处理异常：' + type(exc).__name__, task, 'warn')
                        task['retry'] = (now_cn() + timedelta(seconds=60)).isoformat()
            await asyncio.sleep(0.5)
