"""行情源的公共小工具：东财限流保护 + 腾讯行情（备用 / 主力源）

为什么要有：2026-11-30 盘中东财 push2 接口因为请求太频繁把本机 IP 临时拒了（Remote end closed connection），
看盘台的数据一会有一会没有。现在的做法：
- 高频的东西（关注个股报价 / 五档 / 分时、关联股、美港股）走腾讯 qt.gtimg.cn，量大也不容易被拒
- 只有东财才有的（逐笔、主力资金、东财概念板块、台股韩股日股）降低频率，并且失败后自动「冷静」一段时间
  （1 分钟起，每次翻倍，最多 10 分钟），期间不再打东财，页面继续显示上一次的数据
"""
from __future__ import annotations

import logging
import threading
import time

import requests

log = logging.getLogger("srcs")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"}


class _Gate:
    """东财限流保护：所有高频调用共用一个闸门"""

    def __init__(self):
        self.lock = threading.Lock()
        self.until = 0.0
        self.backoff = 60.0
        self.last = 0.0
        self.fails = 0

    def ok(self) -> bool:
        return time.time() >= self.until

    def wait_turn(self, gap: float = 0.8):
        with self.lock:
            d = self.last + gap - time.time()
            if d > 0:
                time.sleep(d)
            self.last = time.time()

    def fail(self, why: str = ""):
        with self.lock:
            self.fails += 1
            self.until = time.time() + self.backoff
            log.warning("东财接口失败，暂停 %d 秒再试（%s）", self.backoff, str(why)[:80])
            self.backoff = min(self.backoff * 2, 600)

    def succ(self):
        if self.fails:
            log.info("东财接口恢复")
        self.fails, self.backoff, self.until = 0, 60.0, 0.0

    def left(self) -> int:
        return max(0, int(self.until - time.time()))


EM = _Gate()


def em_get(session: requests.Session, url: str, params: dict, timeout: int = 8) -> dict:
    """带闸门的东财请求；闸门关着时直接抛错，让调用方用上一次的数据"""
    if not EM.ok():
        raise RuntimeError(f"东财接口冷静中（还剩 {EM.left()} 秒）")
    EM.wait_turn()
    try:
        r = session.get(url, params=params, timeout=timeout, headers={"Connection": "close"})
        r.raise_for_status()
        js = r.json() or {}
    except Exception as e:  # noqa: BLE001
        EM.fail(str(e))
        raise
    EM.succ()
    return js.get("data") or {}


# ---------------- 腾讯行情 ----------------
def tx_code(code: str) -> str:
    """A 股 / ETF / 指数代码 → 腾讯代码。已经带前缀（us / hk / sh / sz / bj）的原样返回"""
    if code[:2] in ("us", "hk", "sh", "sz", "bj"):
        return code
    if code[0] in "569":
        return "sh" + code
    if code[0] in "48":
        return "bj" + code
    return "sz" + code


def tx_quotes(session: requests.Session, codes: list[str], timeout: int = 8) -> dict[str, list[str]]:
    """腾讯批量行情：返回 {腾讯代码: 字段列表}（字段用 ~ 分隔）"""
    out: dict[str, list[str]] = {}
    for i in range(0, len(codes), 60):
        r = session.get("https://qt.gtimg.cn/q=" + ",".join(codes[i:i + 60]), timeout=timeout, headers=UA)
        r.raise_for_status()
        for line in r.content.decode("gbk", "ignore").split(";"):
            line = line.strip()
            if not line.startswith("v_") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            f = v.strip('"').split("~")
            if len(f) > 32:
                out[k[2:]] = f
    return out


def fnum(v):
    try:
        return None if v in (None, "", "-") else float(v)
    except (TypeError, ValueError):
        return None


def tx_row(f: list[str]) -> dict:
    """腾讯字段 → 通用行情（A 股 / ETF / 指数 / 美股 / 港股通用的那部分）"""
    a = fnum(f[37]) if len(f) > 37 else None
    return {"name": f[1], "code": f[2].split(".")[0] if not f[2].startswith(".") else f[2][1:], "price": fnum(f[3]),
            "prev": fnum(f[4]), "open": fnum(f[5]), "chg": fnum(f[31]), "pct": fnum(f[32]), "high": fnum(f[33]),
            "low": fnum(f[34]), "amount_raw": a, "turnover": fnum(f[38]) if len(f) > 38 else None, "ts": f[30]}
