"""Persistent per-target state transitions and a coalescing notification outbox."""

from datetime import datetime, timedelta

from .models import DIRECTIONS, Segment, money
from .planner import total

COOLDOWN = timedelta(minutes=12)
STAGES = [(0, '现在开售'), (60, '开售前 1 分钟'), (900, '开售前 15 分钟')]


def describe(s):
    return f'{s.train} {s.depart:%m-%d %H:%M} {s.origin}→{s.dest} ' f'{s.seat} {money(s.price)}' + (
        f' · 起售 {s.sale_at:%m-%d %H:%M}' if s.sale_at else ''
    )


def enqueue(task, key, directions, title, detail, now):
    task['pending'][key] = {'dirs': list(directions), 'title': title, 'body': detail, 'at': now.isoformat()}


def target(direction, s):
    return direction + '/' + s.identity


def observe(task, direction, s: Segment, now):
    name = target(direction, s)
    memo = task['state'].setdefault(name, {})
    log = None
    if s.status == 'available':
        last = memo.get('sent')
        if last and now - datetime.fromisoformat(last) < COOLDOWN:
            log = f'{DIRECTIONS[direction]} {s.train} {s.seat} 有票，冷却中，未重复推送'
        elif memo.get('status') != 'available':
            enqueue(
                task, 'ticket:' + name, [direction], '目标方案有票，请打开 12306 下单', describe(s), now
            )
    elif s.status != 'unknown':
        task['pending'].pop('ticket:' + name, None)
    if s.status != 'unknown':
        memo['status'] = s.status
    if s.waitlist is not None:
        if 'waitlist' in memo and memo['waitlist'] != s.waitlist and task['criteria']['waitlist']:
            state = '可候补' if s.waitlist else '暂不可候补'
            enqueue(task, 'wait:' + name, [direction], '候补状态变化', describe(s) + ' · ' + state, now)
        memo['waitlist'] = s.waitlist
    return log


def transfer_details(task):
    """An available transfer segment does not mean both tickets can be bought."""
    labels = {'available': '有票', 'sold': '售罄', 'presale': '未开售', 'unknown': '待核实'}
    for direction, rows in task['selected'].items():
        if len(rows) < 2:
            continue
        parts = [Segment.model_validate(s) for s in rows]
        ready = all(s.status == 'available' for s in parts)
        detail = '\n'.join(f'{describe(s)} · {labels[s.status]}' for s in parts)
        for s in parts:
            event = task['pending'].get('ticket:' + target(direction, s))
            if event:
                event['title'] = (
                    '目标方案有票，请打开 12306 下单' if ready else '换乘部分区段有票，请核对其余区段'
                )
                event['body'] = detail


def sale_events(task, now):
    changed = False
    for direction, segments in task['selected'].items():
        for row in segments:
            if not row.get('sale_at'):
                continue
            s = Segment.model_validate(row)
            name = target(direction, s)
            key = 'sale:' + name
            left = (s.sale_at - now).total_seconds()
            if left < -90 or s.depart <= now or s.status == 'available':
                changed |= task['pending'].pop(key, None) is not None
                continue
            if left > 900:
                continue
            # On startup within a reminder window send just the current stage.
            seconds, stage = next(x for x in STAGES if left <= x[0])
            stamp = f'{s.sale_at.isoformat()}/{seconds}'
            memo = task['state'].setdefault(name, {})
            if memo.get('sale') != stamp:
                memo['sale'] = stamp
                enqueue(task, key, [direction], stage, describe(s), now)
                changed = True
    return changed


def lower_price(task, choices, now):
    selected = task['selected']
    old = total(s['price'] for rows in selected.values() for s in rows)
    if old is None:
        return
    cutoff = min(task.get('best', old), old)
    for item in choices:
        if item['price'] is None or item['price'] >= cutoff:
            break
        parts = [Segment.model_validate(s) for leg in item['legs'].values() for s in leg['segments']]
        if any(s.status not in ('presale', 'available') for s in parts):
            continue
        detail = f"{money(old)} → {money(item['price'])}，请自行决定是否切换\n" + '\n'.join(
            f'{DIRECTIONS[d]}：' + ' + '.join(describe(Segment.model_validate(s)) for s in leg['segments'])
            for d, leg in item['legs'].items()
        )
        enqueue(task, 'cheaper', selected.keys(), '发现更低方案', detail, now)
        task['best'] = item['price']
        return


def summary(pending):
    directions = {d for event in pending.values() for d in event['dirs']}
    scope = '往返组合' if len(directions) == 2 else '仅' + DIRECTIONS[next(iter(directions))]
    titles = list(dict.fromkeys(e['title'] for e in pending.values()))
    title = f'【{scope}】' + ' · '.join(titles)
    lines = []
    for event in pending.values():
        label = DIRECTIONS[event['dirs'][0]] if len(event['dirs']) == 1 else '往返'
        lines.append(f"{label} · {event['title']}\n{event['body']}")
    return title, '\n'.join(dict.fromkeys(lines))


def acknowledge(task, delivered, now):
    for key, event in delivered.items():
        if task['pending'].get(key) != event:
            continue
        del task['pending'][key]
        if key.startswith('ticket:'):
            task['state'][key[7:]]['sent'] = now.isoformat()
