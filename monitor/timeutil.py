"""北京时间与交易时段"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

BJ = ZoneInfo("Asia/Shanghai")

TRADING = "trading"   # 盘中 9:00-15:30（交易日）
AFTER = "after"       # 盘后 15:30-24:00、7:00-9:00，以及非交易日白天
NIGHT = "night"       # 深夜 0:00-7:00


def now_bj() -> datetime:
    return datetime.now(BJ)


def ts() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def to_bj(epoch: int | float) -> datetime:
    return datetime.fromtimestamp(epoch, BJ)


def fmt(epoch: int | float, f: str = "%m-%d %H:%M") -> str:
    return to_bj(epoch).strftime(f)


class Calendar:
    def __init__(self, holidays: list[str]):
        self.holidays = {date.fromisoformat(h) for h in holidays}

    def is_trading_day(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays

    def session(self, dt: datetime | None = None) -> str:
        dt = dt or now_bj()
        t = dt.time()
        if t < time(7, 0):
            return NIGHT
        if self.is_trading_day(dt.date()) and time(9, 0) <= t < time(15, 30):
            return TRADING
        return AFTER

    def in_continuous_auction(self, dt: datetime | None = None) -> bool:
        dt = dt or now_bj()
        if not self.is_trading_day(dt.date()):
            return False
        t = dt.time()
        return time(9, 30) <= t <= time(11, 30) or time(13, 0) <= t <= time(15, 0)

    def prev_trading_day(self, d: date) -> date:
        d = d - timedelta(days=1)
        while not self.is_trading_day(d):
            d -= timedelta(days=1)
        return d


_FRACTION = re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})[:.]\d{1,6}$")


def parse_time(v, naive_tz=BJ) -> int | None:
    """把各种时间格式（秒/毫秒时间戳、ISO 字符串）转成秒级时间戳。

    naive_tz：不带时区的字符串按哪个时区理解。默认北京时间（国内网站的时间）；
    传 None 表示按本机时区理解（lark-cli 这类本地命令行工具输出的是本机时间）。
    """
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        s = str(v).strip()
        if s.isdigit():
            x = float(s)
        else:
            m = _FRACTION.match(s)
            if m:  # 东方财富公告时间 "2026-10-30 21:42:19:713" 这类带毫秒的写法
                s = m.group(1)
            dt = None
            try:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            except ValueError:
                for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M"):
                    try:
                        dt = datetime.strptime(s, f)
                        break
                    except ValueError:
                        pass
            if dt is None:
                return None
            if dt.tzinfo is None:
                dt = dt.astimezone() if naive_tz is None else dt.replace(tzinfo=naive_tz)
            return int(dt.timestamp())
    if x > 1e12:
        x /= 1000.0
    return int(x)


def local_shift_to_real(stored: int) -> int:
    """修正历史数据用：本机时间的字符串被误当成北京时间时，存下来的时间比真实时间早几个小时。
    返回需要加回去的秒数（以美国西部时间为例：冬令时 16 小时，夏令时 15 小时）"""
    shift = 8 * 3600 - int(datetime.fromtimestamp(stored).astimezone().utcoffset().total_seconds())
    # 用修正后的时刻再算一次，跨夏令时切换的那几个小时也能算对
    return 8 * 3600 - int(datetime.fromtimestamp(stored + shift).astimezone().utcoffset().total_seconds())
