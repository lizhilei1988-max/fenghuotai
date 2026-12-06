"""股价异动检测：触发后回查原因并按红色推送"""
from __future__ import annotations

import json
import logging

from .timeutil import fmt, now_bj, ts
from . import stock

log = logging.getLogger(__name__)


class AnomalyDetector:
    def __init__(self, ctx):
        self.ctx = ctx
        self.db = ctx.db
        a = ctx.cfg.section("anomaly")
        self.fast = float(a.get("fast_move_pct", 2.0))
        self.levels = [float(x) for x in a.get("day_levels", [3.0, 5.0, 7.0])]
        self.vol_ratio = float(a.get("volume_ratio", 3.0))
        self.diverge = float(a.get("diverge_pct", 3.0))
        self.cooldown = int(a.get("cooldown_minutes", 30)) * 60
        self.symbol = (ctx.cfg.get("quotes", "symbol", "") or stock.code(ctx.cfg))
        bm = ctx.cfg.section("quotes").get("benchmarks", {})
        self.bench = bm.get("沪深300ETF") or next(iter(bm.values()), None)

    def _price_at(self, symbol: str, t: int):
        return self.db.one(
            "SELECT * FROM quotes WHERE symbol=? AND ts<=? ORDER BY ts DESC LIMIT 1", (symbol, t)
        )

    def _cool(self, kind: str) -> bool:
        last = self.db.get_state(f"anomaly_last:{kind}") or 0
        return ts() - last >= self.cooldown

    def _mark(self, kind: str):
        self.db.set_state(f"anomaly_last:{kind}", ts())

    def check(self) -> list[dict]:
        if not self.ctx.cal.in_continuous_auction():
            return []
        now = ts()
        cur = self._price_at(self.symbol, now)
        if not cur or now - cur["ts"] > 120 or not cur["last_close"]:
            return []
        hits = []
        day_pct = (cur["price"] / cur["last_close"] - 1) * 100

        # 1. 5 分钟急涨急跌
        p5 = self._price_at(self.symbol, now - 300)
        if p5 and p5["price"] and now - p5["ts"] < 420:
            m5 = (cur["price"] / p5["price"] - 1) * 100
            if abs(m5) >= self.fast and self._cool("fast"):
                hits.append({"kind": "fast", "desc": f"5 分钟内{'急涨' if m5 > 0 else '急跌'} {m5:+.2f}%"})

        # 2. 日内首次越过关键幅度
        today = now_bj().strftime("%Y-%m-%d")
        crossed = set(self.db.get_state(f"anomaly_levels:{today}") or [])
        for lv in self.levels:
            for sign in (1, -1):
                key = f"{sign * lv:+.0f}"
                if key in crossed:
                    continue
                if (sign > 0 and day_pct >= lv) or (sign < 0 and day_pct <= -lv):
                    crossed.add(key)
                    hits.append({"kind": f"level{key}", "desc": f"日内涨跌幅首次{'突破' if sign > 0 else '跌破'} {sign * lv:+.0f}%（现 {day_pct:+.2f}%）"})
        limit = 9.9  # 主板涨跌停 10%
        if abs(day_pct) >= limit and f"limit{today}" not in crossed:
            crossed.add(f"limit{today}")
            hits.append({"kind": "limit", "desc": "触及涨停" if day_pct > 0 else "触及跌停"})
        self.db.set_state(f"anomaly_levels:{today}", sorted(crossed))

        # 3. 放量：最近 5 分钟成交量 vs 过去 20 日同时段均值
        if p5 and self._cool("volume"):
            v5 = (cur["vol"] or 0) - (p5["vol"] or 0)
            base = self._hist_5min_vol(now)
            if base and v5 > 0 and v5 / base >= self.vol_ratio:
                hits.append({"kind": "volume", "desc": f"5 分钟放量，为近期同时段均值的 {v5 / base:.1f} 倍"})

        # 4. 与沪深300 背离
        if self.bench and self._cool("diverge"):
            b = self._price_at(self.bench, now)
            if b and b["last_close"]:
                b_pct = (b["price"] / b["last_close"] - 1) * 100
                if abs(day_pct - b_pct) >= self.diverge:
                    hits.append({"kind": "diverge", "desc": f"与沪深300 偏离 {day_pct - b_pct:+.2f} 个百分点（个股 {day_pct:+.2f}%，沪深300 {b_pct:+.2f}%）"})

        for h in hits:
            if h["kind"] in ("fast", "volume", "diverge"):
                self._mark(h["kind"])
            h.update({"price": cur["price"], "day_pct": round(day_pct, 2), "ts": now})
        return hits

    def _hist_5min_vol(self, now: int) -> float | None:
        """过去最多 20 个交易日、同一时刻前后 5 分钟的成交量均值（数据积累 3 天后才启用）"""
        vals = []
        for d in range(1, 31):
            t = now - d * 86400
            a = self._price_at(self.symbol, t)
            b = self._price_at(self.symbol, t - 300)
            if a and b and t - a["ts"] < 120 and a["ts"] - b["ts"] < 420 and a["vol"] >= b["vol"]:
                vals.append(a["vol"] - b["vol"])
            if len(vals) >= 20:
                break
        if len(vals) < 3:
            return None
        return sum(vals) / len(vals)

    def recent_context(self, minutes: int = 60) -> list[dict]:
        """异动时回看过去 60 分钟各来源里已判断为非噪音的信息"""
        rows = self.db.q(
            """SELECT source, channel, summary, level, credibility, ts FROM items
               WHERE ts>? AND stage='judged' AND level!='grey' ORDER BY ts DESC LIMIT 30""",
            (ts() - minutes * 60,),
        )
        return [dict(r) for r in rows]

    def explain(self, hits: list[dict]) -> str:
        """让 Kimi 根据最近信息给出异动原因；找不到则返回'原因待查'"""
        ctx_items = self.recent_context()
        if not ctx_items or not self.ctx.kimi.available:
            return "原因待查"
        try:
            out = self.ctx.kimi.chat(
                "你是 A 股分析师。根据异动描述和最近一小时的信息，判断最可能的原因。"
                "只能依据给出的信息；如果信息不足以解释，只回答'原因待查'。不超过 60 字。",
                json.dumps({"异动": [h["desc"] for h in hits], "最近信息": [
                    {"时间": fmt(i["ts"] or 0), "来源": i["source"], "等级": i["level"], "内容": i["summary"]}
                    for i in ctx_items]}, ensure_ascii=False),
                max_tokens=300, purpose="report", task="deep",
            )
            return out.strip() or "原因待查"
        except Exception as e:  # noqa: BLE001
            log.warning("异动原因分析失败：%s", e)
            return "原因待查"
