"""Domain types. Times are naive China Standard Time; all money is integer fen."""

from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CST = timezone(timedelta(hours=8))
SEATS = ('二等座', '一等座', '商务座', '特等座', '高级软卧', '软卧', '动卧', '硬卧', '软座', '硬座', '无座')
DIRECTIONS = {'out': '去程', 'back': '返程'}
Station = Annotated[str, Field(pattern=r'^[\u3400-\u9fffA-Za-z0-9·（）()]{1,20}$')]
Clock = Annotated[str, Field(pattern=r'^([01]\d|2[0-3]):[0-5]\d$')]
Channel = Literal['bark', 'ntfy', 'serverchan', 'pushplus']
Status = Literal['available', 'sold', 'presale', 'unknown']


def now_cn() -> datetime:
    return datetime.now(CST).replace(tzinfo=None, microsecond=0)


def money(fen: int | None) -> str:
    return '票价待核实' if fen is None else '¥' + f'{fen / 100:.2f}'.rstrip('0').rstrip('.')


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Window(Model):
    day: date
    start: Clock
    end: Clock
    offset: int = Field(default=0, ge=0, le=3)

    @model_validator(mode='after')
    def ordered(self):
        if self.start > self.end:
            raise ValueError('时间窗结束时间不能早于开始时间，请分别选择同一天的时刻')
        return self


class Criteria(Model):
    origin: Station
    dest: Station
    out: Window
    back: Window
    seats: list[str] = Field(default_factory=list, max_length=len(SEATS))
    trains: list[Annotated[str, Field(pattern=r'^[A-Z0-9]{1,10}$')]] = Field(
        default_factory=list, max_length=15
    )
    types: list[Literal['G', 'D', 'K']] = Field(default_factory=list, max_length=3)
    transfers: bool = False
    hubs: list[Station] = Field(default_factory=list, max_length=2)
    min_transfer: int = Field(default=35, ge=10, le=240)
    latest: Clock = '23:59'
    flex: int = Field(default=60, ge=0, le=240)
    waitlist: bool = True
    same_station: bool = False
    same_period: bool = False

    @model_validator(mode='after')
    def valid(self):
        if self.origin == self.dest:
            raise ValueError('出发站和到达站不能相同')
        if self.back.day < self.out.day:
            raise ValueError('返程日期不能早于去程')
        if set(self.seats) - set(SEATS):
            raise ValueError('不支持的席别')
        if self.origin in self.hubs or self.dest in self.hubs:
            raise ValueError('中转站不能与起点或终点相同')
        return self


class Segment(Model):
    train: str
    origin: str
    dest: str
    depart: datetime
    arrive: datetime
    seat: str
    price: int | None = Field(ge=0)
    status: Status
    sale_at: datetime | None = None
    waitlist: bool | None = None

    @property
    def identity(self) -> str:
        return f'{self.depart.date()}:{self.train}:{self.origin}:{self.dest}:{self.seat}'


class TaskForm(Model):
    owner: str = Field(min_length=1, max_length=24, pattern=r'^[^\x00-\x1f\x7f]+$')
    criteria: Criteria
    channel: Channel = 'bark'
    push_key: str = Field(default='', max_length=512, repr=False)
    clear_key: bool = False
    cheaper: bool = True


class Selection(Model):
    # Only IDs from the latest server-side search can become monitored targets.
    option: str = Field(pattern=r'^[a-f0-9]{20}$')
    sale_times: dict[str, datetime] = Field(default_factory=dict, max_length=4)


class ManualLeg(Model):
    train: Annotated[str, Field(pattern=r'^[A-Z0-9]{1,10}$')]
    seat: str = Field(max_length=8)
    depart: datetime
    arrive: datetime
    sale_at: datetime
    price: int | None = Field(default=None, gt=0, le=1000000)

    @model_validator(mode='after')
    def valid(self):
        if any(t.tzinfo for t in (self.depart, self.arrive, self.sale_at)) or self.seat not in SEATS:
            raise ValueError('请使用北京时间和标准席别')
        if not self.sale_at < self.depart < self.arrive:
            raise ValueError('请核对起售、出发和到达时间顺序')
        return self


class Manual(Model):
    out: ManualLeg | None = None
    back: ManualLeg | None = None


class Switch(Model):
    enabled: bool
