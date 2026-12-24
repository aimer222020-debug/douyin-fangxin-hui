"""Read-only, anonymous access to the public 12306 station and left-ticket data."""

import json
import re
from asyncio import Lock, sleep
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import Callable

import httpx

from .models import Segment


class QueryError(Exception):
    """Safe to show to the caller; never include response text or transport errors."""


_STATIONS = 'https://kyfw.12306.cn/otn/resources/js/framework/station_name.js'
_TICKETS = 'https://kyfw.12306.cn/otn/leftTicket/query'
_GAP = 2.0
_MAX_BYTES = 4 * 1024 * 1024
_INVALID = '12306 公开数据格式异常，已暂停查询'
_BLOCKED = re.compile(
    r'验证|频繁|限流|受限|登录|稍后再试|访问异常|captcha|access denied|too many requests', re.I
)

# Public pipe-delimited row: inventory column, seat code, display name.
_SEATS = (
    (32, '9', '商务座'),
    (25, 'P', '特等座'),
    (31, 'M', '一等座'),
    (30, 'O', '二等座'),
    (21, '6', '高级软卧'),
    (23, '4', '软卧'),
    (33, 'F', '动卧'),
    (28, '3', '硬卧'),
    (24, '2', '软座'),
    (29, '1', '硬座'),
    (26, 'WZ', '无座'),
)


class _Stations:
    def __init__(self, text: str):
        # Read just the string assignment; never execute downloaded JavaScript.
        match = re.fullmatch(r'''(?:var\s+)?station_names\s*=\s*(['"])(@[^'"]+)\1\s*;?''', text)
        if not match:
            raise QueryError(_INVALID)
        self.names: dict[str, str] = {}
        self.codes: dict[str, str] = {}
        self.cities: dict[str, list[str]] = {}
        for entry in match[2].strip('@').split('@'):
            fields = entry.split('|')
            if len(fields) < 3 or not re.fullmatch(r'[A-Z]{3}', fields[2]):
                raise QueryError(_INVALID)
            name, code = fields[1:3]
            if not name or re.search(r'[<>\r\n]', name) or self.names.get(code, name) != name:
                raise QueryError(_INVALID)
            self.names[code] = name
            self.codes[name] = code
            if len(fields) > 7 and fields[7]:
                self.cities.setdefault(fields[7], []).append(code)

    def resolve(self, name: str) -> tuple[str, set[str]]:
        # Prefer an actual station name. An explicit 站 suffix narrows a city
        # query (e.g. 北京) to the station of that name (北京站).
        name = name.strip()
        exact = name not in self.codes and name.endswith('站')
        if exact:
            name = name[:-1]
        elif name not in self.codes and name.endswith('市') and name[:-1] in self.cities:
            name = name[:-1]
        members = [] if exact else self.cities.get(name, [])
        code = self.codes.get(name) or (members[0] if members else None)
        if not code:
            raise QueryError('未找到对应的公开车站，请核对中文站名')
        return code, {code, *members}


def _fares(encoded: str) -> dict[str, int]:
    # yp_info_new (39) only. Each record is seat code + 5 digits in jiao
    # + 4 inventory digits. 3xxx denotes standing, not a second seated fare.
    if not re.fullmatch(r'(?:[A-Z0-9][0-9]{9})+', encoded):
        return {}
    values: dict[str, set[int]] = {}
    for i in range(0, len(encoded), 10):
        count = int(encoded[i + 6 : i + 10])
        if count >= 4000:
            continue
        code = 'WZ' if count >= 3000 else encoded[i]
        values.setdefault(code, set()).add(int(encoded[i + 1 : i + 6]) * 10)
    # Conflicting berth prices or placeholders cannot identify a single fare.
    return {code: next(iter(v)) for code, v in values.items() if len(v) == 1 and 0 not in v}


def _sale_time(label: str, depart: datetime) -> datetime | None:
    # The button may contain line breaks and omit the year. Never infer the
    # sale day from a fixed presale window or from a bare clock time.
    match = re.search(
        r'(?<!\d)(?:(?:(\d{4})[年-])?(\d{1,2})[月-](\d{1,2})日?|(今日|今天|明日|明天))'
        r'\s*(\d{1,2}):(\d{2})\s*(?:起售|开售)',
        label,
    )
    if not match:
        return None
    year, month, day, relative, hour, minute = match.groups()
    try:
        if relative:
            when = datetime.now(timezone(timedelta(hours=8))).date()
            if relative.startswith('明'):
                when += timedelta(days=1)
        else:
            previous = (int(month), int(day)) > (depart.month, depart.day)
            when = date(int(year) if year else depart.year - previous, int(month), int(day))
        sale = datetime.combine(when, time(int(hour), int(minute)))
    except (ValueError, OverflowError):
        return None
    if sale > depart or (not year and (depart - sale).days > 31):
        return None  # A month/day far outside this trip is ambiguous, not last year's sale.
    return sale


def _inventory(value: str, can_buy: bool) -> str:
    if value in ('无', '售罄', '候补', '候补已满', '0'):
        return 'sold'
    if can_buy and (value == '有' or re.fullmatch(r'[1-9][0-9]{0,3}', value)):
        return 'available'
    return 'unknown'


def _waitlist(value: str, code: str, fields: list[str]) -> bool | None:
    if value == '候补已满':
        return False
    if value == '候补':
        return True
    if len(fields) > 37 and fields[37] == '0':
        return False
    if len(fields) > 38 and fields[37] == '1':
        # A train flag alone is insufficient without the seat exclusions.
        excluded = fields[38]
        if re.fullmatch(r'(?:[9PMO64F321]|WZ)*', excluded):
            return code not in excluded
    return None


def _segments(
    row: str, day: date, names: dict, stations: _Stations, origins: set[str], destinations: set[str]
) -> list[Segment]:
    fields = row.split('|')
    if len(fields) < 34 or not re.fullmatch(r'[A-Z0-9]{1,10}', fields[3]):
        raise QueryError(_INVALID)
    start, end = fields[6:8]
    for code in (start, end):
        if code not in stations.names or names.get(code, stations.names[code]) != stations.names[code]:
            raise QueryError(_INVALID)
    if start not in origins or end not in destinations:
        return []  # 12306 may expand a specific station to others in the same city.
    if not all(re.fullmatch(r'[0-9]{2}:[0-5][0-9]', s) for s in fields[8:10]):
        raise QueryError(_INVALID)
    if not re.fullmatch(r'[0-9]{1,3}:[0-5][0-9]', fields[10]):
        raise QueryError(_INVALID)
    # Column 13 is the train's original running date, not the boarding date.
    depart = datetime.combine(day, time.fromisoformat(fields[8]))
    hours, minutes = map(int, fields[10].split(':'))
    arrive = depart + timedelta(hours=hours, minutes=minutes)
    if arrive <= depart or arrive.strftime('%H:%M') != fields[9]:
        raise QueryError(_INVALID)

    label = re.sub(r'<br\s*/?>', ' ', fields[1], flags=re.I)
    if '<' in label or _BLOCKED.search(label):
        raise QueryError(_INVALID)
    stopped = any(word in label for word in ('停运', '停售', '停止发售', '暂停发售', '暂停售票'))
    presale = not stopped and any(word in label for word in ('起售', '开售', '待售'))
    sale_at = _sale_time(label, depart) if presale else None
    can_buy = fields[11] == 'Y'
    fares = _fares(fields[39]) if len(fields) > 39 else {}
    types = fields[35] if len(fields) > 35 else ''
    result = []
    for column, code, seat in _SEATS:
        value = fields[column].strip()
        if value in ('', '--', '-') and not (presale and code in types):
            continue
        if '<' in value or '>' in value or _BLOCKED.search(value):
            raise QueryError(_INVALID)
        if presale:
            status = 'presale'
        elif stopped:
            status = 'unknown'
        else:
            status = _inventory(value, can_buy)
        result.append(
            Segment(
                train=fields[3],
                origin=stations.names[start],
                dest=stations.names[end],
                depart=depart,
                arrive=arrive,
                seat=seat,
                price=fares.get(code),
                status=status,
                sale_at=sale_at,
                waitlist=_waitlist(value, code, fields) if status == 'sold' else None,
            )
        )
    return result


def _parse(
    text: str, day: date, stations: _Stations, origins: set[str], destinations: set[str]
) -> list[Segment]:
    obj = json.loads(text)
    if not isinstance(obj, dict) or obj.get('status') is not True or obj.get('httpstatus', 200) != 200:
        raise QueryError('12306 未接受公开余票查询，已暂停请求')
    data = obj.get('data')
    if not isinstance(data, dict):
        raise QueryError(_INVALID)
    for part in (obj, data):
        if any(
            part.get(k) for k in ('message', 'messages', 'msg', 'error', 'c_url', 'captcha', 'needCheck')
        ):
            raise QueryError('12306 返回错误或要求验证，已暂停请求')
        if any(isinstance(v, str) and _BLOCKED.search(v) for v in part.values()):
            raise QueryError('12306 限制访问或要求验证，已暂停查询')
    rows, names = data.get('result'), data.get('map', {})
    if not isinstance(rows, list) or not isinstance(names, dict):
        raise QueryError(_INVALID)
    result = []
    for row in rows:
        if not isinstance(row, str):
            raise QueryError(_INVALID)
        result.extend(_segments(row, day, names, stations, origins, destinations))
    return result


def _retry_after(value: str) -> float:
    if value.isascii() and value.isdigit():
        return float(value)
    try:
        return (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return 0


class PublicRail:
    def __init__(self):
        self._client = httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False)
        self._lock = Lock()
        self._stations: _Stations | None = None
        self._next = self._blocked_until = 0.0
        self._backoff = 300

    async def close(self):
        async with self._lock:
            await self._client.aclose()

    async def _read[T](self, url: str, parse: Callable[[str], T], params: dict | None = None) -> T:
        now = monotonic()
        if now < self._blocked_until:
            raise QueryError('12306 公开查询退避中，请稍后再试')
        if self._next > now:
            await sleep(self._next - now)
        retry = 0
        try:
            async with self._client.stream('GET', url, params=params) as response:
                if 'retry-after' in response.headers:
                    retry = _retry_after(response.headers['retry-after'])
                if response.is_redirect:
                    raise QueryError('12306 要求跳转，已拒绝并暂停查询')
                if response.status_code in (401, 403, 429) or retry > 0:
                    raise QueryError('12306 限制访问或要求验证，已暂停查询')
                if response.status_code != 200:
                    raise QueryError('12306 公开服务返回错误，已暂停查询')
                if 'html' in response.headers.get('content-type', '').lower():
                    raise QueryError('12306 返回网页而非公开数据，已暂停查询')
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > _MAX_BYTES:
                        raise QueryError(_INVALID)
                    body.extend(chunk)
            text = body.decode('utf-8-sig').strip()
            if not text or text.startswith('<'):
                raise QueryError(_INVALID)
            result = parse(text)
        except (httpx.HTTPError, OSError):
            self._blocked_until = monotonic() + max(30, retry)
            raise QueryError('12306 公开查询网络异常，请稍后再试') from None
        except (QueryError, httpx.InvalidURL, ValueError, OverflowError, RecursionError) as exc:
            self._blocked_until = monotonic() + max(self._backoff, retry)
            self._backoff = min(3600, self._backoff * 2)
            if isinstance(exc, QueryError):
                raise
            raise QueryError(_INVALID) from None
        finally:
            # Never carry a response cookie to the next anonymous request.
            self._client.cookies.clear()
            self._next = monotonic() + _GAP
        self._backoff = 300
        return result

    async def query(self, origin: str, dest: str, day: date) -> list[Segment]:
        async with self._lock:
            if self._client.is_closed:
                raise QueryError('公开查询已关闭')
            if self._stations is None:
                self._stations = await self._read(_STATIONS, _Stations)
            stations = self._stations
            start, origins = stations.resolve(origin)
            end, destinations = stations.resolve(dest)
            if start == end:
                raise QueryError('出发站和到达站不能相同')
            params = {
                'leftTicketDTO.train_date': day.isoformat(),
                'leftTicketDTO.from_station': start,
                'leftTicketDTO.to_station': end,
                'purpose_codes': 'ADULT',
            }
            return await self._read(
                _TICKETS, lambda text: _parse(text, day, stations, origins, destinations), params
            )
