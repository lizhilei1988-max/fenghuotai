"""实时看盘台：交易时段每分钟抓一次盘面，算情绪、找异动、发提醒（结合飞书 / X 消息）

数据：东方财富免费接口（涨停池 / 炸板池 / 跌停池 / 昨日涨停池 / 指数 / 概念板块），
关注个股和对比 ETF 用已有的行情快照（quotes 表，每 10 秒一次），消息用本地数据库。
不占 tushare 的请求额度（tushare 不适合盘中高频）。

输出：数据文件夹/live/latest.json（页面读取）、YYYY-MM-DD.json（当天分时序列和提醒）
"""
from __future__ import annotations

import json
import os
import logging
import time
from collections import Counter, defaultdict
from datetime import datetime, time as dtime
from pathlib import Path

from . import stock
from . import fupan
from .timeutil import BJ, now_bj

log = logging.getLogger("live")

PUSH_RULES = {"zb_rate", "dt_spread", "high_drop", "yzt_neg", "wave_news", "temp_drop"}  # 这些推微信，其余只在页面显示
MAX_PUSH_PER_HOUR = 6


class Live:
    def __init__(self, ctx):
        self.ctx = ctx
        self.dir = Path(ctx.cfg.data_dir) / "live"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.day = None
        self.series: list[dict] = []
        self.alerts: list[dict] = []
        self.fired: set[str] = set()
        self.pushed: list[float] = []
        self.ctxday: dict = {}
        self.first_zt: dict[str, str] = {}
        self.keep: dict[str, tuple] = {}

    # ---------- 当天初始化：读上一交易日的复盘做背景 ----------
    def _load_day(self, d):
        self.day = d
        p = self.dir / f"{d.isoformat()}.json"
        if p.exists():
            try:
                j = json.loads(p.read_text(encoding="utf-8"))
                self.series, self.alerts = j.get("series", []), j.get("alerts", [])
                self.fired = set(j.get("fired", []))
            except Exception:  # noqa: BLE001
                self.series, self.alerts, self.fired = [], [], set()
        else:
            self.series, self.alerts, self.fired = [], [], set()
        prev = self.ctx.cal.prev_trading_day(d)
        fp = Path(self.ctx.cfg.data_dir) / "fupan" / f"{prev.isoformat()}.json"
        info = {"prev": prev.isoformat(), "ladder": [], "reasons": {}, "sectors": [], "summary": {}}
        if fp.exists():
            try:
                j = json.loads(fp.read_text(encoding="utf-8"))
                info["ladder"] = [r for r in j.get("ladder", []) if r.get("boards", 0) >= 2]
                info["sectors"] = [r["sector"] for r in j.get("sectors", [])[:8]]
                info["summary"] = j.get("summary", {})
            except Exception:  # noqa: BLE001
                pass
        rp = Path(self.ctx.cfg.data_dir) / "fupan" / "raw" / f"{prev.isoformat()}.json"
        if rp.exists():
            try:
                raw = json.loads(rp.read_text(encoding="utf-8"))
                from . import fupan_ts
                info["reasons"] = fupan_ts.reasons((raw.get("ts") or {}).get("kpl"))
            except Exception:  # noqa: BLE001
                pass
        self.ctxday = info

    def active(self) -> bool:
        n = now_bj()
        return self.ctx.cal.is_trading_day(n.date()) and dtime(9, 15) <= n.time() <= dtime(15, 3)

    # ---------- 一次快照 ----------
    def tick(self):
        n = now_bj()
        if self.day != n.date():
            self._load_day(n.date())
        f = fupan.Fetcher(timeout=10)
        d = n.date()
        from .srcs import EM

        def keep(name, fn, em=False):
            """取数失败（或东财限流冷静中）就沿用上一次成功的结果，避免页面数字忽有忽无、误发提醒"""
            if em and not EM.ok():
                f.errors.append(f"{name}：东财限流冷静中，沿用 {self.keep.get(name, (None, ''))[1] or '—'} 的数据")
                return (self.keep.get(name) or ([], ""))[0]
            n0 = len(f.errors)
            v = f.safe(name, fn, default=None)
            if v and len(f.errors) == n0:
                self.keep[name] = (v, now_bj().strftime("%H:%M"))
                if em:
                    EM.succ()
                return v
            if em and len(f.errors) > n0:
                EM.fail(f.errors[-1])
            return (self.keep.get(name) or ([], ""))[0] if len(f.errors) > n0 else (v or [])
        zt = fupan.norm_pool(keep("涨停池", lambda: f.pool("zt", d)) or [], "zt")
        zb = fupan.norm_pool(keep("炸板池", lambda: f.pool("zb", d)) or [], "zb")
        dt = fupan.norm_pool(keep("跌停池", lambda: f.pool("dt", d)) or [], "dt")
        yzt = fupan.norm_pool(keep("昨日涨停池", lambda: f.pool("yzt", d)) or [], "yzt")
        idx = keep("指数", f.indices, em=True) or []
        concept = keep("概念板块", lambda: f.clist("m:90+t:3", "f3,f12,f14,f62,f128,f136", fid="f3",
                                                  name="概念涨幅", max_pages=1), em=True) or []
        reasons = self.ctxday.get("reasons", {})
        for s in zt:
            r = reasons.get(s["code"])
            s["sector"] = (r["reason"].split("+")[0] if r and r.get("reason") else s["industry"])
        zt_codes = {s["code"]: s for s in zt}
        hhmm = n.strftime("%H:%M")
        for s in zt:
            self.first_zt.setdefault(s["code"], hhmm)

        y_p = [s["pct"] for s in yzt if s["pct"] is not None]
        yzt_avg = round(sum(y_p) / len(y_p), 2) if y_p else None
        zb_rate = round(len(zb) / (len(zt) + len(zb)) * 100, 1) if (zt or zb) else None
        promo = round(sum(s["code"] in zt_codes for s in yzt) / len(yzt) * 100, 1) if yzt else None
        max_b = max([s["boards"] for s in zt] or [0])
        ind = {x["code"]: x for x in idx}

        loss = len([s for s in dt if not fupan._is_st(s["name"])]) + \
            len([s for s in yzt if (s["pct"] or 0) <= -5 and s["code"] not in {x["code"] for x in dt}])
        tp = fupan.temperature(len([s for s in zt if not fupan._is_st(s["name"])]), zb_rate, max_b, promo, loss)
        prev_temp = (self.ctxday.get("summary") or {}).get("temp")
        fii, hs = self._quote(stock.code(self.ctx.cfg)), self._quote("510300")
        sec = Counter(s["sector"] for s in zt if not fupan._is_st(s["name"]))
        snap = {
            "time": n.strftime("%Y-%m-%d %H:%M:%S"), "date": d.isoformat(), "prev": self.ctxday.get("prev"),
            "temp": tp["score"], "temp_parts": [{"item": k, "score": v} for k, v in tp["parts"].items()],
            "temp_prev": prev_temp, "phase_prev": (self.ctxday.get("summary") or {}).get("phase"), "loss": loss,
            "mood": _mood(tp["score"], prev_temp, self.series),
            "zt": len(zt), "zb": len(zb), "dt": len(dt), "zb_rate": zb_rate, "yzt_avg": yzt_avg,
            "yzt_up": round(sum(p > 0 for p in y_p) / len(y_p) * 100, 1) if y_p else None, "promo": promo,
            "max_boards": max_b, "max_names": "、".join(s["name"] for s in zt if s["boards"] == max_b)[:40],
            "indices": idx, "fii": fii, "hs300": hs,
            "sectors": [{"sector": k, "count": v, "new15": self._sector_new(k, v)} for k, v in sec.most_common(12)],
            "zt_all": sorted(({"time": s["first_time"][:5], "name": s["name"], "code": s["code"], "sector": s["sector"],
                               "reason": _reason(reasons.get(s["code"])), "industry": s["industry"], "boards": s["boards"],
                               "stat": f"{s['zt_days']}天{s['zt_count']}板" if s.get("zt_days") else "", "pct": s["pct"],
                               "fund_yi": fupan._yi(s["fund"]), "fmv_yi": fupan._yi(s["fmv"]), "turnover": s["turnover"],
                               "breaks": s["breaks"]} for s in zt), key=lambda r: r["time"], reverse=True),
            "zb_all": sorted(({"time": s["first_time"][:5], "name": s["name"], "code": s["code"], "pct": s["pct"],
                               "sector": s["industry"], "industry": s["industry"], "breaks": s["breaks"],
                               "fmv_yi": fupan._yi(s["fmv"]), "turnover": s["turnover"]} for s in zb), key=lambda r: r["time"], reverse=True),
            "dt_all": [{"name": s["name"], "code": s["code"], "pct": s["pct"], "sector": s["industry"], "industry": s["industry"],
                        "boards": s["boards"], "fmv_yi": fupan._yi(s["fmv"]), "turnover": s["turnover"],
                        "yzt": "昨日涨停" if s["code"] in {y["code"] for y in yzt} else ""} for s in dt],
            "zb_list": sorted(({"time": s["first_time"][:5], "name": s["name"], "code": s["code"], "pct": s["pct"],
                                "sector": s["industry"]} for s in zb), key=lambda r: r["time"], reverse=True)[:30],
            "dt_list": [{"name": s["name"], "code": s["code"], "pct": s["pct"], "sector": s["industry"],
                         "boards": s["boards"]} for s in dt][:30],
            "high": self._high(yzt, zt_codes, zb, dt),
            "concept_top": [{"name": x.get("f14"), "pct": fupan._num(x.get("f3")), "net_yi": fupan._yi(fupan._num(x.get("f62"))),
                             "leader": x.get("f128")} for x in concept if not fupan._junk_concept(x.get("f14"))][:15],
            "news": self._news(),
            "errors": f.errors,
        }
        point = {"t": hhmm, "temp": tp["score"], "zt": snap["zt"], "zb": snap["zb"], "dt": snap["dt"], "zb_rate": zb_rate, "yzt_avg": yzt_avg,
                 "promo": promo, "sh": (ind.get("000001") or {}).get("pct"), "cyb": (ind.get("399006") or {}).get("pct"),
                 "fii": fii.get("pct") if fii else None, "sec": dict(sec.most_common(20))}
        self.series = [p for p in self.series if p["t"] != hhmm] + [point]
        snap["new_zt"] = snap["zt_all"][:40]
        self._rules(snap, n)
        snap["series"] = [{k: v for k, v in p.items() if k != "sec"} for p in self.series]
        snap["alerts"] = self.alerts[-60:][::-1]
        tmp = self.dir / "latest.json.tmp"  # 先写临时文件再改名，网页不会读到写了一半的文件
        tmp.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.dir / "latest.json")
        (self.dir / f"{d.isoformat()}.json").write_text(json.dumps(
            {"series": self.series, "alerts": self.alerts, "fired": sorted(self.fired)}, ensure_ascii=False), encoding="utf-8")
        return snap

    def _quote(self, sym):
        try:
            r = self.ctx.db.one("SELECT ts, price, last_close, amount FROM quotes WHERE symbol=? ORDER BY ts DESC LIMIT 1", (sym,))
            if not r or not r["last_close"]:
                return {}
            return {"price": r["price"], "pct": round((r["price"] / r["last_close"] - 1) * 100, 2),
                    "amount_yi": round((r["amount"] or 0) / 1e8, 2),
                    "time": datetime.fromtimestamp(r["ts"], BJ).strftime("%H:%M:%S")}
        except Exception:  # noqa: BLE001
            return {}

    def _sector_new(self, sector, count):
        """15 分钟内新增涨停数"""
        old = [p for p in self.series if p["t"] <= (now_bj().replace(second=0) - _td(15)).strftime("%H:%M")]
        base = (old[-1].get("sec") or {}).get(sector, 0) if old else 0
        return count - base if old else 0

    def _high(self, yzt, zt_codes, zb, dt):
        """昨天的连板高标今天怎么样"""
        zb_c, dt_c = {s["code"] for s in zb}, {s["code"] for s in dt}
        ypct = {s["code"]: s["pct"] for s in yzt}
        out = []
        for r in sorted(self.ctxday.get("ladder", []), key=lambda r: -r["boards"])[:20]:
            c = r["code"]
            pct = ypct.get(c)
            if c in zt_codes:
                st = f"晋级 {zt_codes[c]['boards']} 板"
            elif c in dt_c:
                st = "跌停"
            elif c in zb_c:
                st = "炸板"
            elif pct is not None and pct <= -5:
                st = "大跌"
            elif pct is not None and pct < 0:
                st = "走弱"
            else:
                st = "震荡"
            out.append({"name": r["name"], "code": c, "boards_yday": r["boards"], "pct": pct, "status": st,
                        "sector": r.get("sector", "")})
        return out

    def _news(self):
        try:
            since = int(time.time()) - 3600
            rows = self.ctx.db.q("SELECT ts, source, channel, level, summary, text, impact FROM items WHERE ts>? AND "
                                 "level IN ('red','yellow') ORDER BY ts DESC LIMIT 25", (since,))
            return [{"time": datetime.fromtimestamp(r["ts"], BJ).strftime("%H:%M"), "source": fupan.SRC_NAME.get(r["source"], r["source"]),
                     "channel": r["channel"] or "", "level": {"red": "🔴", "yellow": "🟡"}.get(r["level"], ""),
                     "impact": r["impact"] or "", "text": (r["summary"] or r["text"] or "")[:120]} for r in rows]
        except Exception:  # noqa: BLE001
            return []

    def _mentions(self, words: list[str], minutes: int = 30) -> list[dict]:
        words = [w for w in words if w and len(w) >= 2]
        if not words:
            return []
        try:
            rows = self.ctx.db.q("SELECT ts, source, channel, text FROM items WHERE ts>? AND source IN ('feishu','x','xueqiu','tech_news') "
                                 "ORDER BY ts DESC LIMIT 400", (int(time.time()) - minutes * 60,))
        except Exception:  # noqa: BLE001
            return []
        out = []
        for r in rows:
            t = r["text"] or ""
            if any(w in t for w in words):
                out.append({"time": datetime.fromtimestamp(r["ts"], BJ).strftime("%H:%M"), "channel": r["channel"] or r["source"],
                            "text": t[:100].replace("\n", " ")})
            if len(out) >= 3:
                break
        return out

    # ---------- 提醒规则 ----------
    def _fire(self, key, rule, level, text, n, extra=None):
        if key in self.fired:
            return
        self.fired.add(key)
        a = {"time": n.strftime("%H:%M"), "rule": rule, "level": level, "text": text, "extra": extra or []}
        self.alerts.append(a)
        log.info("盘中提醒 [%s] %s", level, text)
        if rule in PUSH_RULES and getattr(self.ctx, "pusher", None):
            now = time.time()
            self.pushed = [t for t in self.pushed if now - t < 3600]
            if len(self.pushed) < MAX_PUSH_PER_HOUR:
                self.pushed.append(now)
                body = text + ("\n\n相关消息：\n" + "\n".join(f"- {m['time']} {m['channel']}：{m['text']}" for m in extra) if extra else "")
                try:
                    self.ctx.pusher.send(f"【盘中·{level}】{text[:28]}", body + "\n\n（实时看盘台 http://127.0.0.1:8848/live）", "live_alert")
                except Exception as e:  # noqa: BLE001
                    log.warning("盘中提醒推送失败：%s", e)

    def _rules(self, s, n):
        t = n.time()
        after10 = t >= dtime(10, 0)
        ago = lambda m: next((p for p in reversed(self.series[:-1]) if p["t"] <= (n.replace(second=0) - _td(m)).strftime("%H:%M")), None)  # noqa: E731
        # 1 炸板率
        if after10 and s["zb_rate"] is not None and s["zt"] + s["zb"] >= 30:
            for th in (40, 50):
                if s["zb_rate"] >= th:
                    self._fire(f"zb_rate_{th}", "zb_rate", "谨慎", f"炸板率升到 {s['zb_rate']}%（涨停 {s['zt']}、炸板 {s['zb']}），封板质量变差，打板要谨慎", n)
        # 0 情绪温度急升急降（30 分钟变化 ≥20 分）
        p30 = ago(30)
        if p30 and p30.get("temp") is not None:
            dlt = s["temp"] - p30["temp"]
            if dlt <= -20:
                self._fire(f"temp_drop_{n.hour}", "temp_drop", "谨慎", f"情绪急降：温度 30 分钟内从 {p30['temp']} 降到 {s['temp']}，注意高位兑现和亏钱效应", n)
            elif dlt >= 20:
                self._fire(f"temp_up_{n.hour}", "temp_up", "关注", f"情绪升温：温度 30 分钟内从 {p30['temp']} 升到 {s['temp']}", n)
        # 2 跌停扩散
        p15 = ago(15)
        if p15 and s["dt"] >= 10 and s["dt"] - p15["dt"] >= 5:
            self._fire(f"dt_spread_{s['dt'] // 10}", "dt_spread", "谨慎", f"跌停扩散：现在 {s['dt']} 家（15 分钟前 {p15['dt']} 家），亏钱效应在扩大，管住手", n)
        # 3 昨日涨停平均转负 / 转正
        if after10 and s["yzt_avg"] is not None:
            if s["yzt_avg"] < 0:
                self._fire("yzt_neg", "yzt_neg", "谨慎", f"昨日涨停股今天平均 {s['yzt_avg']}%，市场在杀接力，追高要小心", n)
            elif "yzt_neg" in self.fired and s["yzt_avg"] > 1:
                self._fire("yzt_back", "yzt_back", "修复", f"昨日涨停平均收益回正到 {s['yzt_avg']}%，接力情绪修复", n)
        # 4 高标
        for h in s["high"][:3]:
            if h["status"] in ("跌停", "大跌"):
                self._fire(f"high_{h['code']}", "high_drop", "谨慎", f"高标{h['status']}：{h['name']}（昨天 {h['boards_yday']} 板）现 {float(h['pct']):+.2f}%，高位风险释放", n)
            elif h["status"].startswith("晋级"):
                self._fire(f"high_up_{h['code']}", "high_up", "关注", f"高标{h['status']}：{h['name']}，情绪延续", n)
        # 5 板块涨停潮 + 消息共振
        for sec in s["sectors"]:
            if sec["count"] >= 4 and sec["new15"] >= 3:
                stocks = [r["name"] for r in s["zt_all"] if r["sector"] == sec["sector"]][:3]
                m = self._mentions([sec["sector"]] + stocks)
                if m:
                    self._fire(f"wave_{sec['sector']}", "wave_news", "共振",
                               f"消息+盘面共振：{sec['sector']} 15 分钟内新增 {sec['new15']} 只涨停（共 {sec['count']} 只：{'、'.join(stocks)}），群里/X 刚有相关消息", n, m)
                else:
                    self._fire(f"wave_{sec['sector']}", "wave", "异动",
                               f"板块涨停潮：{sec['sector']} 15 分钟内新增 {sec['new15']} 只涨停（共 {sec['count']} 只），暂未在群里/X 找到对应消息", n)


def _reason(r):
    if not r or not r.get("reason"):
        return ""
    return "昨日：" + r["reason"] + (f"｜{r['theme']}" if r.get("theme") else "")


def _mood(score, prev, series):
    """一句话描述实时情绪"""
    trend = ""
    if len(series) >= 15:
        d = score - (series[-15].get("temp") or score)
        trend = "，最近 15 分钟在升温" if d >= 8 else ("，最近 15 分钟在降温" if d <= -8 else "")
    base = "情绪很热" if score >= 75 else "情绪偏暖" if score >= 50 else "情绪偏冷" if score >= 25 else "情绪冰点"
    vs = ""
    if prev is not None:
        vs = f"（昨天收盘 {prev} 分）"
    return base + vs + trend


def _td(minutes):
    from datetime import timedelta
    return timedelta(minutes=minutes)


def loop(ctx, stop):
    """交易时段且实时看盘台开着才取数（关着不跑，省接口和额度；盘中提醒也只在开着时发）"""
    from . import web
    lv = Live(ctx)
    while not stop.is_set():
        try:
            if lv.active() and web.viewing("live"):
                lv.tick()
                stop.wait(60)
                continue
        except Exception as e:  # noqa: BLE001
            log.error("实时看盘出错：%s", e, exc_info=True)
        stop.wait(10)
