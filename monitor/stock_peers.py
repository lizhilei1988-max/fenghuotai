"""关注个股专区 · 联动看板（交易时段每 30 秒一次，一次请求拉完）

- 同产业链关联股：服务器整机 / 光模块 / PCB·铜连接 / 液冷·电源 / AI 芯片 / 消费电子，
  每只附「近 60 个交易日和关注个股的日涨跌相关系数」（每天算一次）
- 相关板块：东财概念 / 行业指数（名单在 [peers] boards）
- 科技股整体：科创50、创业板指、科技 / 人工智能 / 通信 / 半导体 / 计算机 ETF
- 外围：台湾加权、恒生、恒生科技、韩国 KOSPI、日经、纳指期货；美股纳斯达克、科技龙头
名单在 config.toml 的 [peers] 里改；也可以在 数据文件夹/fupan/peers.json 里写 {"groups": [["组名", [["代码","名称"], ...]], ...]} 覆盖默认
数据：高频部分走腾讯行情（稳定），东财只用来补板块 / 台韩日 / 主力资金 / 相关系数，2 分钟一次，被限流时沿用上次
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

from .timeutil import BJ, now_bj

log = logging.getLogger("stock_peers")
H = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}

GROUPS = [
    ("服务器整机", [("000977", "浪潮信息"), ("603019", "中科曙光"), ("000938", "紫光股份"), ("603296", "华勤技术"),
                ("000034", "神州数码"), ("002261", "拓维信息")]),
    ("光模块/CPO", [("300308", "中际旭创"), ("300502", "新易盛"), ("300394", "天孚通信"), ("002281", "光迅科技"),
                  ("000988", "华工科技"), ("603083", "剑桥科技")]),
    ("PCB/铜连接", [("002463", "沪电股份"), ("300476", "胜宏科技"), ("002916", "深南电路"), ("600183", "生益科技"),
                 ("002475", "立讯精密")]),
    ("液冷/电源", [("002837", "英维克"), ("002851", "麦格米特"), ("300870", "欧陆通"), ("300499", "高澜股份")]),
    ("AI芯片", [("688256", "寒武纪"), ("688041", "海光信息"), ("688981", "中芯国际")]),
    ("消费电子", [("002241", "歌尔股份"), ("300433", "蓝思科技"), ("002600", "领益智造"), ("601231", "环旭电子")]),
]
BOARDS = ["90.BK1161", "90.BK1128", "90.BK1136", "90.BK1138", "90.BK1168", "90.BK1792", "90.BK0735", "90.BK1037",
          "90.BK1036", "90.BK0666"]                                   # 东财概念 / 行业（只有东财有，2 分钟一次）
TECH = ["sh000688", "sz399006", "sh515000", "sz159819", "sh515880", "sh512480", "sh512720"]   # 腾讯
GLOBAL_EM = ["100.TWII", "100.KS11", "100.N225", "103.NQ00Y"]       # 台 / 韩 / 日 / 纳指期货（东财，2 分钟一次）
GLOBAL_TX = ["hkHSI", "hkHSTECH"]                                    # 港股（腾讯，约 15 分钟延时）
GLOBAL_ORDER = ["TWII", "HSI", "HSTECH", "KS11", "N225", "NQ00Y"]
US = ["us.IXIC", "us.NDX", "usSOXX", "usNVDA", "usAAPL", "usMSFT", "usAVGO", "usTSM", "usAMD", "usDELL", "usSMCI",
      "usANET", "usMU", "usHPE", "usMETA", "usGOOGL", "usAMZN"]          # 腾讯
US_INDEX = ["us.IXIC", "us.NDX", "usSOXX"]                          # 没配名单时只看美股大盘
SHORT = {"Arista Networks Inc": "Arista", "Meta Platforms Inc-A": "Meta", "半导体ETF-iShares": "费城半导体ETF",
         "费城半导体ETF-iShares": "费城半导体ETF",
         "小型纳指当月连续": "纳指期货", "恒生科技指数": "恒生科技"}


def _secid(code: str) -> str:
    return ("1." if code[0] in "569" else "0.") + code


def _f(v):
    try:
        return None if v in (None, "-", "") else float(v)
    except (TypeError, ValueError):
        return None


def _corr(a: list[float], b: list[float]) -> float | None:
    n = len(a)
    if n < 20:
        return None
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if not va or not vb:
        return None
    return round(sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb), 2)


class Peers:
    def __init__(self, ctx, code: str):
        self.ctx, self.code = ctx, code
        self.s = requests.Session()
        self.s.headers.update(H)
        self.dir = Path(ctx.cfg.data_dir) / "live"
        # 联动名单：优先用 config.toml 的 [peers]；没填时，只有盯的是默认示例股票才用内置的示例名单
        from . import stock
        pc = ctx.cfg.section("peers") or {}
        example = stock.code(ctx.cfg) == stock.DEFAULT_CODE
        self.groups = [(n, [tuple(x) for x in arr]) for n, arr in pc["groups"]] if pc.get("groups") else (
            GROUPS if example else [])
        self.boards = list(pc.get("boards") or (BOARDS if example else []))
        self.us = list(pc.get("us") or (US if example else US_INDEX))
        p = Path(ctx.cfg.data_dir) / "fupan" / "peers.json"
        if p.exists():
            try:
                g = json.loads(p.read_text(encoding="utf-8")).get("groups")
                if g:
                    self.groups = [(name, [tuple(x) for x in arr]) for name, arr in g]
            except Exception as e:  # noqa: BLE001
                log.warning("peers.json 读不了，用默认名单：%s", e)
        self.corr: dict[str, dict] = {}
        self.corr_day = None
        self.corr_busy = False
        self.own: list[dict] = []
        self.own_at = 0.0
        self.last: dict = {}
        self.last_at = 0.0
        self.em_last: dict = {}
        self.em_at = 0.0
        self.em_ok_time = ""

    # ---------- 相关系数：每天一次，后台算 ----------
    def _closes(self, secid: str, n: int = 62) -> dict[str, float]:
        from .srcs import em_get
        d = em_get(self.s, "https://push2his.eastmoney.com/api/qt/stock/kline/get", {
            "secid": secid, "klt": 101, "fqt": 1, "lmt": n, "end": "20500101",
            "fields1": "f1,f2,f3", "fields2": "f51,f53"})
        out = {}
        for k in d.get("klines") or []:
            d, c = k.split(",")[:2]
            out[d] = float(c)
        return out

    def _build_corr(self):
        try:
            p = self.dir / "fii_peers_corr.json"
            today = now_bj().date().isoformat()
            if p.exists():
                old = json.loads(p.read_text(encoding="utf-8"))
                if old.get("date") == today:
                    self.corr, self.corr_day = old["rows"], today
                    return
            base = self._closes(_secid(self.code))
            days = sorted(base)
            # 只用今天之前的完整交易日
            days = [d for d in days if d < today][-61:]
            rb = [base[days[i]] / base[days[i - 1]] - 1 for i in range(1, len(days))]
            rows = {}
            for _, arr in self.groups:
                for code, _name in arr:
                    try:
                        c = self._closes(_secid(code))
                        ok = [i for i in range(1, len(days)) if days[i] in c and days[i - 1] in c]
                        a = [rb[i - 1] for i in ok]
                        b = [c[days[i]] / c[days[i - 1]] - 1 for i in ok]
                        d5 = [d for d in sorted(c) if d < today][-6:]
                        rows[code] = {"corr": _corr(a, b),
                                      "pct5": round((c[d5[-1]] / c[d5[0]] - 1) * 100, 2) if len(d5) == 6 else None}
                    except Exception as e:  # noqa: BLE001
                        log.debug("相关系数 %s 失败：%s", code, e)
                    time.sleep(0.3)
            if len(rows) < sum(len(a) for _, a in self.groups) // 2:
                raise RuntimeError(f"只算出 {len(rows)} 只，可能被限流，稍后重试")
            d5 = days[-6:]
            rows[self.code] = {"corr": 1.0, "pct5": round((base[d5[-1]] / base[d5[0]] - 1) * 100, 2) if len(d5) == 6 else None}
            self.corr, self.corr_day = rows, today
            p.write_text(json.dumps({"date": today, "rows": rows}, ensure_ascii=False), encoding="utf-8")
            log.info("联动看板：相关系数已更新（%d 只）", len(rows))
        except Exception as e:  # noqa: BLE001
            log.warning("相关系数计算失败：%s", e)
        finally:
            self.corr_busy = False

    def _ensure_corr(self):
        if self.corr_day != now_bj().date().isoformat() and not self.corr_busy:
            self.corr_busy = True
            threading.Thread(target=self._build_corr, name="stock_peers_corr", daemon=True).start()

    # ---------- 实时 ----------
    def _em_slow(self) -> dict:
        """东财独有的部分（板块、台韩日、纳指期货、关联股主力资金）：2 分钟一次，失败沿用上次"""
        from .srcs import em_get
        if self.em_last and time.time() - self.em_at < 120:
            return self.em_last
        stocks = [_secid(c) for _, arr in self.groups for c, _ in arr]
        try:
            d = em_get(self.s, "https://push2.eastmoney.com/api/qt/ulist.np/get", {
                "fltt": 2, "invt": 2, "secids": ",".join(self.boards + GLOBAL_EM + stocks),
                "fields": "f12,f13,f14,f2,f3,f6,f62,f104,f105,f128,f124"}, timeout=10)
            diff = d.get("diff") or []
            if isinstance(diff, dict):
                diff = list(diff.values())
            if diff:
                self.em_last = {f"{x.get('f13')}.{x.get('f12')}": x for x in diff}
                self.em_ok_time = now_bj().strftime("%H:%M")
        except Exception as e:  # noqa: BLE001
            log.debug("联动看板东财部分失败，沿用上次：%s", e)
        self.em_at = time.time()
        return self.em_last

    def get(self, fii_pct: float | None, every: int = 30) -> dict:
        from .srcs import fnum, tx_code, tx_quotes
        if self.last and time.time() - self.last_at < every:
            return self.last
        self._ensure_corr()
        codes = [tx_code(c) for _, arr in self.groups for c, _ in arr] + TECH + GLOBAL_TX + self.us
        tq = tx_quotes(self.s, codes)          # 一次请求（腾讯）
        em = self._em_slow()

        def tx(code, kind="a", **extra):
            f = tq.get(code)
            if not f:
                return None
            name = f[1]
            amt = fnum(f[37]) if len(f) > 37 else None
            # 成交额：A 股 / 港股单位是万元，美股是元（美元）
            amount_yi = (round(amt / 1e4, 2) if kind in ("a", "hk") else round(amt / 1e8, 2)) if amt else None
            ts = f[30]
            t = f"{ts[4:6]}-{ts[6:8]} {ts[8:10]}:{ts[10:12]}" if ts.isdigit() and len(ts) >= 12 else ts[5:16].replace("/", "-")
            is_index = f[2].startswith(".") or code in ("hkHSI", "hkHSTECH")
            return {"code": f[2].lstrip(".").split(".")[0], "name": SHORT.get(name, name), "price": fnum(f[3]),
                    "pct": fnum(f[32]), "amount_yi": None if is_index and kind != "a" else amount_yi, "turnover": fnum(f[38]) if kind == "a" else None,
                    "time": t, "main_yi": None, **extra}

        def emrow(secid):
            x = em.get(secid)
            if not x:
                return None
            ts = x.get("f124")
            name = x.get("f14") or ""
            return {"code": x.get("f12"), "name": SHORT.get(name, name), "price": _f(x.get("f2")), "pct": _f(x.get("f3")),
                    "main_yi": round(_f(x.get("f62")) / 1e8, 2) if _f(x.get("f62")) is not None else None,
                    "up": x.get("f104"), "down": x.get("f105"), "leader": x.get("f128"),
                    "time": datetime.fromtimestamp(ts, BJ).strftime("%m-%d %H:%M") if isinstance(ts, (int, float)) and ts else ""}

        peers, groups = [], []
        for g, arr in self.groups:
            rows = []
            for c, n in arr:
                x = tx(tx_code(c), sector=g)
                if not x:
                    continue
                m = em.get(_secid(c)) or {}
                x["main_yi"] = round(_f(m.get("f62")) / 1e8, 2) if _f(m.get("f62")) is not None else None
                cr = self.corr.get(c) or {}
                x["corr"], x["pct5"] = cr.get("corr"), cr.get("pct5")
                x["rel"] = round(fii_pct - x["pct"], 2) if fii_pct is not None and x["pct"] is not None else None
                rows.append(x)
            rows.sort(key=lambda r: -(r["corr"] if r["corr"] is not None else -9))
            pcts = [r["pct"] for r in rows if r["pct"] is not None]
            avg = round(sum(pcts) / len(pcts), 2) if pcts else None
            corrs = [r["corr"] for r in rows if r["corr"] is not None]
            mains = [r["main_yi"] for r in rows if r["main_yi"] is not None]
            groups.append({"name": g, "avg": avg, "up": sum(p > 0 for p in pcts), "n": len(pcts),
                           "main_yi": round(sum(mains), 2) if mains else None,
                           "corr": round(sum(corrs) / len(corrs), 2) if corrs else None,
                           "rel": round(fii_pct - avg, 2) if fii_pct is not None and avg is not None else None})
            peers += rows
        tech = [t for t in (tx(c) for c in TECH) if t]
        for t in tech:  # 主力资金只有东财有
            m = em.get(("1." if t["code"][0] in "569" else "0.") + t["code"]) or {}
            t["main_yi"] = round(_f(m.get("f62")) / 1e8, 2) if _f(m.get("f62")) is not None else None
        tp = [t["pct"] for t in tech if t["pct"] is not None]
        glob = {r["code"]: r for r in [emrow(s_) for s_ in GLOBAL_EM] + [tx(c, "hk") for c in GLOBAL_TX] if r}
        for code, r in glob.items():
            if code in ("HSI", "HSTECH"):
                r["name"] += "（约15分钟延时）"
        out = {"time": now_bj().strftime("%H:%M:%S"), "groups": groups, "peers": peers,
               "boards": [b for b in (emrow(s_) for s_ in self.boards) if b], "tech": tech,
               "tech_avg": round(sum(tp) / len(tp), 2) if tp else None,
               "global": [glob[c] for c in GLOBAL_ORDER if c in glob],
               "us": [u for u in (tx(c, "us") for c in self.us) if u],
               "own_concepts": self._own(), "corr_day": self.corr_day, "em_time": self.em_ok_time}
        self.last, self.last_at = out, time.time()
        return out

    def _own(self) -> list[dict]:
        """关注个股自己所属的东财概念 / 行业，今天谁强谁弱（2 分钟一次）"""
        from .srcs import EM
        if time.time() - self.own_at > 300 and EM.ok():
            try:
                from .stockinfo import concepts
                self.own = concepts(self.code)
                self.own_at = time.time()
            except Exception as e:  # noqa: BLE001
                log.debug("所属概念失败：%s", e)
        return self.own
