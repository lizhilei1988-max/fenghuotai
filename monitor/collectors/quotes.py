"""实时行情（mootdx，免费直连通达信行情服务器）与隔夜外盘（Yahoo Finance）"""
from __future__ import annotations

import logging

import requests

from ..timeutil import ts
from .. import stock
from .base import Collector

log = logging.getLogger(__name__)

# 测速失败时依次尝试的通达信公开行情服务器
FALLBACK_SERVERS = [
    ("119.147.212.81", 7709), ("115.238.56.198", 7709), ("218.75.126.9", 7709),
    ("124.71.187.122", 7709), ("121.36.81.195", 7709), ("110.41.147.114", 7709),
]


class QuoteCollector(Collector):
    name = "quotes"

    def __init__(self, ctx):
        super().__init__(ctx)
        self._client = None

    def enabled(self) -> bool:
        return bool(self.ctx.cfg.get("quotes", "enabled", True))

    def client(self):
        if self._client is None:
            from mootdx.quotes import Quotes  # pip install mootdx

            kw = dict(market="std", multithread=False, heartbeat=True, timeout=10)
            server = self.ctx.cfg.get("quotes", "server")  # 可选：["ip", 端口]
            if server:
                self._client = Quotes.factory(server=(server[0], int(server[1])), **kw)
                return self._client
            try:
                self._client = Quotes.factory(**kw)
            except (ValueError, IndexError, TypeError):
                # 首次使用没有服务器配置：先测速选最快的服务器（会写入 ~/.mootdx/config.json）
                try:
                    self._client = Quotes.factory(bestip=True, **kw)
                except Exception:  # noqa: BLE001
                    self._client = None
                    for ip in FALLBACK_SERVERS:
                        try:
                            c = Quotes.factory(server=ip, **kw)
                            c.quotes(symbol=["601138"])
                            self._client = c
                            break
                        except Exception:  # noqa: BLE001
                            continue
                    if self._client is None:
                        raise RuntimeError("所有通达信行情服务器都连不上")
        return self._client

    def symbols(self) -> list[str]:
        q = self.ctx.cfg.section("quotes")
        return [q.get("symbol", "") or stock.code(self.ctx.cfg), *q.get("benchmarks", {}).values()]

    def fetch(self) -> list[dict]:
        """优先用腾讯行情（HTTP，海外访问稳定）；失败再用通达信 mootdx"""
        try:
            rows = fetch_tencent(self.symbols())
            if rows:
                return rows
            log.warning("腾讯行情返回为空，改用通达信")
        except Exception as e:  # noqa: BLE001
            log.warning("腾讯行情失败，改用通达信：%s", e)
        return self.fetch_tdx()

    def fetch_tdx(self) -> list[dict]:
        try:
            df = self.client().quotes(symbol=self.symbols())
        except Exception:
            self._client = None  # 断线重连
            raise
        rows = []
        if df is None or len(df) == 0:
            return rows
        for _, r in df.iterrows():
            code = str(r.get("code"))
            price = float(r.get("price") or 0)
            if price <= 0:
                continue
            rows.append({
                "symbol": code,
                "price": price,
                "last_close": float(r.get("last_close") or 0),
                "vol": float(r.get("vol") or r.get("volume") or 0),
                "amount": float(r.get("amount") or 0),
            })
        return rows

    def run(self) -> int:
        rows = self.fetch()
        now = ts()
        for r in rows:
            self.ctx.db.x(
                "INSERT OR REPLACE INTO quotes(ts,symbol,price,last_close,vol,amount) VALUES(?,?,?,?,?,?)",
                (now, r["symbol"], r["price"], r["last_close"], r["vol"], r["amount"]),
            )
        return len(rows)


def _prefix(code: str) -> str:
    return ("sh" if code[0] in "569" else "bj" if code[0] in "48" else "sz") + code


def fetch_tencent(codes: list[str]) -> list[dict]:
    """腾讯行情：字段 3=现价 4=昨收 6=成交量(手) 37=成交额(万元)"""
    r = requests.get(
        "https://qt.gtimg.cn/q=" + ",".join(_prefix(c) for c in codes),
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"},
        timeout=8,
    )
    r.raise_for_status()
    text = r.content.decode("gbk", errors="ignore")
    if '="' not in text or "~" not in text:
        raise RuntimeError(f"腾讯行情返回异常：HTTP {r.status_code} {text[:150]!r}")
    rows = []
    for line in text.split(";"):
        if "=\"" not in line:
            continue
        f = line.split("=\"", 1)[1].rstrip('"\n ').split("~")
        if len(f) < 38:
            continue
        try:
            price, last_close = float(f[3]), float(f[4])
            vol = float(f[6] or 0)
            amount = float(f[37] or 0) * 10000
        except (ValueError, IndexError):
            continue
        if price <= 0:
            continue
        rows.append({
            "symbol": f[2],
            "price": price,
            "last_close": last_close,
            "vol": vol,
            "amount": amount,
        })
    return rows


def latest(db, symbol: str):
    return db.one("SELECT * FROM quotes WHERE symbol=? ORDER BY ts DESC LIMIT 1", (symbol,))


def overseas(cfg) -> list[dict]:
    """隔夜外盘：最近两个交易日收盘涨跌"""
    out = []
    for name, sym in (cfg.get("overseas", "symbols", {}) or {}).items():
        try:
            r = requests.get(
                f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                params={"range": "5d", "interval": "1d"},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=15,
            )
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            closes = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
            if len(closes) >= 2:
                chg = (closes[-1] / closes[-2] - 1) * 100
                out.append({"name": name, "symbol": sym, "close": round(closes[-1], 2), "chg_pct": round(chg, 2)})
        except Exception as e:  # noqa: BLE001
            log.warning("外盘数据获取失败 %s：%s", sym, e)
            out.append({"name": name, "symbol": sym, "error": "数据缺失"})
    return out
