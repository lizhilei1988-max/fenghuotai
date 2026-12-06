"""实时看盘台 · 关注个股专区（交易时段每 15 秒一次）

- 实时行情和五档盘口、分时、逐笔（3 秒快照）、大笔成交（累计全天）：腾讯行情为主、东财备用；主力资金分时只有东财（每分钟一次，限流时沿用上次）
- 今日关注点位：从当天的开盘分析 / 开盘初稿 / 周一研判 / 上一交易日收盘分析里自动提取，和现价对照
- 联动看板：同产业链关联股（含 60 日相关系数）、相关板块、科技股整体、台港韩日和美股（stock_peers.py）
- 相关消息：数据库里提到这只股票本身、或命中关键词表重点词的飞书 / X / 雪球消息
输出：数据文件夹/live/fii.json；大笔成交另存 fii_big_YYYY-MM-DD.json
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, time as dtime
from pathlib import Path

import requests

from .timeutil import BJ, now_bj
from . import stock

log = logging.getLogger("stock_live")


def _first_label(labels) -> str:
    try:
        arr = json.loads(labels) if isinstance(labels, str) and labels.startswith("[") else str(labels or "").split(",")
        return str(arr[0]).strip() if arr and arr[0] else ""
    except Exception:  # noqa: BLE001
        return ""
UT = "fa5fd1943c7b386f172d6893dbfba10b"  # 东方财富网页前端公开使用的固定参数，不是个人密钥
H = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}


def _f(v):
    try:
        return None if v in (None, "-", "") else float(v)
    except (TypeError, ValueError):
        return None


KW = r"支撑|压力|守住|跌破|跌回|收回|收复|站上|站稳|突破|下探|冲击|点位|价位|低点|高点"


class FiiLive:
    def __init__(self, ctx):
        self.ctx = ctx
        self.code = stock.code(ctx.cfg)
        self.secid = ("1." if self.code[0] in "569" else "0.") + self.code
        self.dir = Path(ctx.cfg.data_dir) / "live"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.s = requests.Session()
        self.s.headers.update(H)
        self.day = None
        self.big: dict[str, dict] = {}
        self.levels: list[dict] = []
        self.levels_at = 0.0
        self.big_yuan = float(ctx.cfg.get("fupan", "big_trade_yuan", 5_000_000))
        self.good: dict[str, tuple[float, object]] = {}
        self.backfilled = False
        from .stock_peers import Peers
        self.peers = Peers(ctx, self.code)

    def active(self) -> bool:
        n = now_bj()
        return self.ctx.cal.is_trading_day(n.date()) and dtime(9, 15) <= n.time() <= dtime(15, 3)

    def _get(self, url, params):
        from .srcs import em_get
        return em_get(self.s, url, params)

    # ---------- 取数：报价 / 五档 / 分时走腾讯（稳），东财备用 ----------
    def quote(self) -> dict:
        from .srcs import fnum, tx_code, tx_quotes
        try:
            f = tx_quotes(self.s, [tx_code(self.code)]).get(tx_code(self.code))
            if not f:
                raise RuntimeError("腾讯没返回")
            q = {"price": fnum(f[3]), "prev": fnum(f[4]), "open": fnum(f[5]), "vol": fnum(f[6]), "outer": fnum(f[7]),
                 "inner": fnum(f[8]), "chg": fnum(f[31]), "pct": fnum(f[32]), "high": fnum(f[33]), "low": fnum(f[34]),
                 "amount_yi": round((fnum(f[37]) or 0) / 1e4, 2), "turnover": fnum(f[38]), "vr": fnum(f[49]),
                 "avg": fnum(f[51]) if len(f) > 51 else None, "src": "腾讯"}
            q["bids"] = [{"p": fnum(f[9 + 2 * i]), "v": fnum(f[10 + 2 * i])} for i in range(5)]
            q["asks"] = [{"p": fnum(f[19 + 2 * i]), "v": fnum(f[20 + 2 * i])} for i in range(5)]
        except Exception as e:  # noqa: BLE001
            log.warning("腾讯报价失败，改用东财：%s", e)
            q = self._quote_em()
        for side in ("bids", "asks"):  # 0 价位（涨跌停时）不显示
            q[side] = [x if x["p"] else {"p": None, "v": None} for x in q[side]]
        bv, av = sum(x["v"] or 0 for x in q["bids"]), sum(x["v"] or 0 for x in q["asks"])
        q["weibi"] = round((bv - av) / (bv + av) * 100, 1) if bv + av else None  # 委比
        return q

    def _quote_em(self) -> dict:
        d = self._get("https://push2.eastmoney.com/api/qt/stock/get", {
            "secid": self.secid, "fltt": 2, "invt": 2, "ut": UT,
            "fields": "f43,f44,f45,f46,f47,f48,f49,f50,f60,f71,f161,f168,f170,f169"})
        q = {"price": _f(d.get("f43")), "high": _f(d.get("f44")), "low": _f(d.get("f45")), "open": _f(d.get("f46")),
             "vol": _f(d.get("f47")), "amount_yi": round((_f(d.get("f48")) or 0) / 1e8, 2), "outer": _f(d.get("f49")),
             "inner": _f(d.get("f161")), "vr": _f(d.get("f50")), "prev": _f(d.get("f60")), "avg": _f(d.get("f71")),
             "turnover": _f(d.get("f168")), "pct": _f(d.get("f170")), "chg": _f(d.get("f169")), "src": "东财"}
        q["bids"] = [{"p": None, "v": None}] * 5
        q["asks"] = [{"p": None, "v": None}] * 5
        return q

    def trends(self) -> tuple[list[dict], float | None]:
        """腾讯分时：每分钟 时间 价格 累计量(手) 累计额(元)"""
        from .srcs import UA
        try:
            r = self.s.get("https://web.ifzq.gtimg.cn/appstock/app/minute/query",
                           params={"code": "sh" + self.code if self.code[0] in "569" else "sz" + self.code},
                           timeout=8, headers=UA)
            r.raise_for_status()
            js = r.json()
            node = next(iter((js.get("data") or {}).values()))
            rows = ((node.get("data") or {}).get("data")) or []
            key = ("sh" if self.code[0] in "569" else "sz") + self.code
            qv = (node.get("qt") or {}).get(key) or []
            pre = _f(qv[4]) if len(qv) > 4 else None
            out, pv, pa = [], 0.0, 0.0
            for line in rows:
                p = line.split(" ")
                if len(p) < 4:
                    continue
                t, price, cv, ca = p[0], _f(p[1]), _f(p[2]) or 0, _f(p[3]) or 0
                vol = max(0.0, cv - pv)
                out.append({"t": f"{t[:2]}:{t[2:4]}", "price": price, "vol": vol, "amount": max(0.0, ca - pa),
                            "avg": round(ca / (cv * 100), 3) if cv else None})
                pv, pa = cv, ca
            if out:
                return out, pre
        except Exception as e:  # noqa: BLE001
            log.warning("腾讯分时失败，改用东财：%s", e)
        d = self._get("https://push2.eastmoney.com/api/qt/stock/trends2/get", {
            "secid": self.secid, "ut": UT, "iscr": 0, "iscca": 0, "ndays": 1,
            "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58"})
        out = []
        for line in d.get("trends") or []:
            p = line.split(",")
            if len(p) < 8:
                continue
            out.append({"t": p[0][-5:], "price": _f(p[2]), "vol": _f(p[5]), "amount": _f(p[6]), "avg": _f(p[7])})
        return out, _f(d.get("preClose"))

    # ---------- 只有东财有的：逐笔、主力资金（降频 + 冷静期） ----------
    def details(self) -> list[dict]:
        """逐笔（3 秒快照）：腾讯为主，东财备用"""
        try:
            out = self._details_tx(pages=2)
            if out:
                return out
        except Exception as e:  # noqa: BLE001
            log.warning("腾讯逐笔失败，改用东财：%s", e)
        return self._details_em()

    def _tx_detail_pages(self) -> int:
        from .srcs import UA
        r = self.s.get("https://stock.gtimg.cn/data/index.php", params={"appn": "detail", "action": "timeline", "c": self._txc()},
                       headers=UA, timeout=8)
        m = re.search(r'\[(\d+),"([^"]*)"\]', r.content.decode("gbk", "ignore"))
        if not m or m.group(1) != now_bj().strftime("%Y%m%d"):
            return 0
        return len([x for x in m.group(2).split("|") if x])

    def _tx_detail_page(self, p: int) -> list[dict]:
        from .srcs import UA
        r = self.s.get("https://stock.gtimg.cn/data/index.php", params={"appn": "detail", "action": "data", "c": self._txc(), "p": p},
                       headers=UA, timeout=8)
        m = re.search(r'\[\d+,"([^"]*)"\]', r.content.decode("gbk", "ignore"))
        out = []
        for item in (m.group(1).split("|") if m else []):
            f = item.split("/")
            if len(f) < 7:
                continue
            price, vol, amt = _f(f[2]), _f(f[4]), _f(f[5])
            out.append({"t": f[1], "price": price, "vol": vol, "amount_wan": round((amt or 0) / 1e4, 1),
                        "side": {"B": "买", "S": "卖"}.get(f[6], "中性")})
        return out

    def _details_tx(self, pages: int = 2) -> list[dict]:
        n = self._tx_detail_pages()
        out = []
        for p in range(max(0, n - pages), n):
            out += self._tx_detail_page(p)
        return out

    def backfill_big(self):
        """当天第一次运行（比如盘中重启）时，把全天的大笔成交补齐（腾讯，约 70 页，慢慢拉）"""
        try:
            n = self._tx_detail_pages()
            for p in range(n):
                for x in self._tx_detail_page(p):
                    if x["amount_wan"] * 1e4 >= self.big_yuan:
                        self.big[f"{x['t']},{x['price']},{x['vol']}"] = x
                time.sleep(0.15)
            log.info("大笔成交已补齐：%d 页，%d 笔", n, len(self.big))
        except Exception as e:  # noqa: BLE001
            log.warning("大笔成交补齐失败：%s", e)

    def _txc(self) -> str:
        return ("sh" if self.code[0] in "569" else "sz") + self.code

    def _details_em(self) -> list[dict]:
        d = self._get("https://push2.eastmoney.com/api/qt/stock/details/get", {
            "secid": self.secid, "ut": UT, "pos": -500, "fields1": "f1,f2,f3,f4", "fields2": "f51,f52,f53,f54,f55"})
        out = []
        for line in d.get("details") or []:
            p = line.split(",")
            if len(p) < 5:
                continue
            price, vol = _f(p[1]), _f(p[2])
            side = {"2": "买", "1": "卖"}.get(p[4], "中性")
            out.append({"t": p[0], "price": price, "vol": vol, "amount_wan": round((price or 0) * (vol or 0) * 100 / 1e4, 1),
                        "side": side})
        return out

    def fflow(self) -> list[dict]:
        d = self._get("https://push2.eastmoney.com/api/qt/stock/fflow/kline/get", {
            "secid": self.secid, "ut": UT, "lmt": 0, "klt": 1, "fields1": "f1,f2,f3,f7",
            "fields2": "f51,f52,f53,f54,f55,f56"})
        out = []
        for line in d.get("klines") or []:
            p = line.split(",")
            if len(p) < 6:
                continue
            out.append({"t": p[0][-5:], "main": round((_f(p[1]) or 0) / 1e8, 3), "small": round((_f(p[2]) or 0) / 1e8, 3),
                        "mid": round((_f(p[3]) or 0) / 1e8, 3), "big": round((_f(p[4]) or 0) / 1e8, 3),
                        "super": round((_f(p[5]) or 0) / 1e8, 3)})
        return out

    # ---------- 关注点位 ----------
    def load_levels(self, ref_price: float | None) -> list[dict]:
        if time.time() - self.levels_at < 300 and self.levels:
            return self.levels
        self.levels_at = time.time()
        d = now_bj().date()
        ca = Path(self.ctx.cfg.data_dir) / "analysis"
        prev = self.ctx.cal.prev_trading_day(d)
        files = [(ca / f"{d.isoformat()}_开盘分析.md", "开盘分析", r"今天要盯的信号"),
                 (ca / f"{d.isoformat()}_开盘初稿.md", "开盘初稿", r"今天要盯的信号"),
                 (ca / f"{prev.isoformat()}_收盘分析.md", "昨日收盘分析", r"明天要盯的信号")]
        files += [(p, p.stem[11:], None) for p in sorted(ca.glob(f"{d.isoformat()}_*研判*.md"))]
        out, seen = [], set()
        for p, src, sec in files:
            if not p.exists():
                continue
            text = p.read_text(encoding="utf-8")
            if sec and re.search(sec, text):
                text = text[re.search(sec, text).start():]
                m = re.search(r"\n#+\s|\n[一二三四五六七八九十]、", text[10:])
                text = text[: m.start() + 10] if m else text[:1500]
            for line in text.splitlines():
                if not re.search(KW, line):
                    continue
                clean = re.sub(r"[*#>`]", "", line).strip(" -")
                # 按中文标点切成小句，每个数字只配它所在那一句的说明
                for clause in re.split(r"[；;。，,]|(?<=）)、", clean):
                    for a, b in re.findall(r"(\d{2,3}\.\d{1,2})(?:\s*(?:元)?\s*[–\-~至到]\s*(\d{2,3}\.\d{1,2}))?", clause):
                        lo, hi = float(a), (float(b) if b else None)
                        if hi is not None and hi < lo:
                            lo, hi = hi, lo
                        if ref_price and not (ref_price * 0.75 <= lo <= ref_price * 1.25):
                            continue
                        if (lo, hi) in seen:
                            continue
                        seen.add((lo, hi))
                        act = "守住/跌破" if re.search(r"守住|跌破|跌回|下探|支撑|低点", clause) else \
                            "站上/突破" if re.search(r"收回|收复|站上|站稳|突破|冲击|压力|高点", clause) else ""
                        note = clause.strip(" 、：:")
                        if len(note) < 12:  # 小句太短就带上整行
                            note = clean
                        out.append({"lo": lo, "hi": hi, "act": act, "src": src, "note": note[:80]})
        # 单个价位如果正好是某个区间的端点，就并到区间里
        ends = {v for x in out if x["hi"] for v in (x["lo"], x["hi"])}
        out = [x for x in out if x["hi"] or x["lo"] not in ends]
        self.levels = sorted(out, key=lambda x: -x["lo"])[:14]
        return self.levels

    # ---------- 相关消息 ----------
    def news(self, hours: int = 4) -> list[dict]:
        try:
            rows = self.ctx.db.q(
                "SELECT ts, source, channel, level, impact, summary, text, kw_labels FROM items WHERE ts>? AND "
                "(kw_labels LIKE '%本体%' OR priority=1 OR source='anomaly') "
                "AND COALESCE(level,'') NOT IN ('grey') ORDER BY ts DESC LIMIT 40", (int(time.time()) - hours * 3600,))
        except Exception:  # noqa: BLE001
            return []
        from .fupan import SRC_NAME
        return [{"time": datetime.fromtimestamp(r["ts"], BJ).strftime("%H:%M"), "source": SRC_NAME.get(r["source"], r["source"]),
                 "channel": r["channel"] or "", "level": {"red": "🔴", "yellow": "🟡", "blue": "🔵"}.get(r["level"] or "", "⚪"),
                 "impact": r["impact"] or "", "tag": "本体" if "本体" in (r["kw_labels"] or "") else _first_label(r["kw_labels"]),
                 "text": (r["summary"] or r["text"] or "")[:140].replace("\n", " ")} for r in rows]

    # ---------- 一次 ----------
    def tick(self):
        n = now_bj()
        if self.day != n.date():
            self.day = n.date()
            self.backfilled = False
            p = self.dir / f"fii_big_{self.day.isoformat()}.json"
            self.big = {}
            if p.exists():
                try:
                    self.big = {f"{x['t']},{x['price']},{x['vol']}": x for x in json.loads(p.read_text(encoding="utf-8"))}
                except Exception:  # noqa: BLE001
                    pass
        if not self.big and not self.backfilled and n.time() >= dtime(9, 31):
            self.backfilled = True
            self.backfill_big()
        errors, stale = [], {}

        def safe(name, fn, default, every: int = 0):
            """成功就记下来；失败或还没到刷新时间，就用上一次成功的数据（页面不会一会有一会没有）"""
            last = self.good.get(name)
            if last and every and time.time() - last[0] < every:
                return last[1]
            try:
                v = fn()
                if v not in (None, {}, [], ([], None)):
                    self.good[name] = (time.time(), v)
                    return v
                raise RuntimeError("返回为空")
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}：{str(e)[:80]}")
                if last:
                    stale[name] = datetime.fromtimestamp(last[0], BJ).strftime("%H:%M:%S")
                    return last[1]
                return default
        q = safe("行情", self.quote, {})
        tr, pre = safe("分时", self.trends, ([], None))
        dts = safe("逐笔", self.details, [], every=15)
        ff = safe("资金流", self.fflow, [], every=60)
        for x in dts:
            if x["amount_wan"] * 1e4 >= self.big_yuan:
                self.big[f"{x['t']},{x['price']},{x['vol']}"] = x
        big = sorted(self.big.values(), key=lambda x: x["t"], reverse=True)
        bb = sum(x["amount_wan"] for x in big if x["side"] == "买")
        bs = sum(x["amount_wan"] for x in big if x["side"] == "卖")
        price = q.get("price")
        levels = [dict(lv) for lv in self.load_levels(price or q.get("prev"))]
        for lv in levels:
            if price:
                lo, hi = lv["lo"], lv["hi"] or lv["lo"]
                # 现价上面的叫压力、下面的叫支撑（随行情自动变）
                if lo <= price <= hi:
                    lv["kind"], lv["status"], lv["dist"] = "区间", "正在区间内", 0.0
                elif price > hi:
                    lv["kind"], lv["status"], lv["dist"] = "支撑", "在上方", round((price / hi - 1) * 100, 2)
                else:
                    lv["kind"], lv["status"], lv["dist"] = "压力", "在下方", round((price / lo - 1) * 100, 2)
            else:
                lv["kind"] = "关注"
        link = safe("联动看板", lambda: self.peers.get(q.get("pct")), {})
        from .srcs import EM
        if not EM.ok():
            errors.append(f"东财接口被限流，冷静中（还剩 {EM.left()} 秒），逐笔 / 资金流 / 板块暂用上一次的数据")
        news = self.news()
        marks = [{"t": m["time"], "level": m["level"], "text": m["text"][:60]} for m in news if m["level"] in ("🔴", "🟡")]
        out = {"time": n.strftime("%Y-%m-%d %H:%M:%S"), "code": self.code, "name": stock.name(self.ctx.cfg),
               "quote": q, "pre": pre or q.get("prev"), "trends": tr, "ticks": dts[-40:][::-1], "big": big[:80],
               "big_stat": {"count": len(big), "buy_wan": round(bb, 1), "sell_wan": round(bs, 1), "net_wan": round(bb - bs, 1),
                            "threshold_wan": round(self.big_yuan / 1e4)},
               "fflow": ff, "main_net_yi": ff[-1]["main"] if ff else None, "levels": levels, "news": news, "marks": marks,
               "link": link, "errors": errors, "stale": stale}
        tmp = self.dir / "fii.json.tmp"  # 先写临时文件再改名，网页不会读到写了一半的文件
        tmp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.dir / "fii.json")
        (self.dir / f"fii_big_{self.day.isoformat()}.json").write_text(json.dumps(big, ensure_ascii=False), encoding="utf-8")
        return out


def loop(ctx, stop):
    """只在实时看盘台开着时刷新：交易时段每 15 秒；盘前 / 收盘后打开时补刷一次"""
    from . import web
    fl = FiiLive(ctx)
    idle_done = None
    while not stop.is_set():
        try:
            if web.viewing("live"):
                if fl.active():
                    fl.tick()
                    stop.wait(15)
                    continue
                n = now_bj()
                slot = (n.date(), n.time() >= dtime(15, 3))
                if idle_done != slot:
                    idle_done = slot
                    fl.tick()
        except Exception as e:  # noqa: BLE001
            log.error("个股专区出错：%s", e, exc_info=True)
        stop.wait(10)
