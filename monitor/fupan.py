"""收盘复盘：情绪 / 资金 / 风险三张地图 + 重点票候选 + 关注个股与舆情

思路来自抖音「马桶思想家」交易知识第 41 集；情绪温度的 5 个分项和阶段划分参考了开源项目
DragonBoard（打板作战室）。所有数字由程序直接计算，AI 只负责写一段结论。

数据（全部免费公开接口，在这台 Mac 上联网获取）：
- 东方财富 push2ex：涨停池、昨日涨停池、炸板池、跌停池
- 东方财富 push2：全市场行情、行业 / 概念板块资金、指数
- 东方财富 datacenter：龙虎榜、机构买卖、营业部明细（约 17:30 后才有当天数据）
- 东方财富人气榜；同花顺涨停原因（可选，取不到就跳过）

输出：数据文件夹/fupan/YYYY-MM-DD.json、latest.json、history.json
"""
from __future__ import annotations

import json
import logging
import statistics
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

import requests
from . import stock

log = logging.getLogger("fupan")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
UT = "7eea3edcaed734bea9cbfc24409ed989"  # 东方财富网页前端公开使用的固定参数，不是个人密钥
A_SHARE_FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"
VERSION = 1


# ============================== 取数 ==============================
class Fetcher:
    def __init__(self, timeout: int = 15):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"})
        self.timeout = timeout
        self.errors: list[str] = []
        self.sources: dict[str, dict] = {}

    def _get(self, url, params=None, tries=4, **kw):
        """失败后换新连接重试（东财常把复用的长连接直接掐掉：Remote end closed connection），等待 2/4/8 秒"""
        last = None
        for i in range(tries):
            try:
                if i:
                    kw["headers"] = {**(kw.get("headers") or {}), "Connection": "close"}
                r = self.s.get(url, params=params, timeout=self.timeout, **kw)
                r.raise_for_status()
                return r
            except Exception as e:  # noqa: BLE001
                last = e
                if i < tries - 1:
                    time.sleep(2 ** (i + 1))
        raise last

    def _mark(self, name, n, t0, note=""):
        self.sources[name] = {"rows": n, "seconds": round(time.time() - t0, 1), "note": note}

    # ---- 涨停 / 跌停 / 炸板池 ----
    def pool(self, kind: str, d: date) -> list[dict]:
        api, sort = {
            "zt": ("getTopicZTPool", "fbt:asc"),
            "yzt": ("getYesterdayZTPool", "zs:desc"),
            "zb": ("getTopicZBPool", "fbt:asc"),
            "dt": ("getTopicDTPool", "fund:asc"),
        }[kind]
        t0 = time.time()
        r = self._get(f"https://push2ex.eastmoney.com/{api}",
                      {"ut": UT, "dpt": "wz.ztzt", "Pageindex": 0, "pagesize": 10000, "sort": sort,
                       "date": d.strftime("%Y%m%d")})
        j = r.json()
        pool = ((j or {}).get("data") or {}).get("pool") or []
        self._mark(f"东财{kind}池", len(pool), t0)
        return pool

    # ---- 行情列表（分页，每页 100）----
    def clist(self, fs: str, fields: str, fid: str = "f6", name: str = "", max_pages: int = 80) -> list[dict]:
        t0 = time.time()
        out, pn = [], 1
        while pn <= max_pages:
            r = self._get("https://push2.eastmoney.com/api/qt/clist/get",
                          {"pn": pn, "pz": 100, "po": 1, "np": 1, "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                           "fltt": 2, "invt": 2, "fid": fid, "fs": fs, "fields": fields})
            data = (r.json() or {}).get("data") or {}
            diff = data.get("diff") or []
            if isinstance(diff, dict):
                diff = list(diff.values())
            out += diff
            total = data.get("total") or 0
            if not diff or len(out) >= total:
                break
            pn += 1
            time.sleep(0.15)
        self._mark(name or fs, len(out), t0)
        return out

    def spot(self) -> list[dict]:
        rows = self.clist(A_SHARE_FS, "f2,f3,f5,f6,f8,f10,f12,f14,f15,f16,f17,f18,f20,f21,f24,f62",
                          name="东财全市场行情")
        out = []
        for x in rows:
            p, pc = _num(x.get("f2")), _num(x.get("f18"))
            if p is None or not pc:
                continue  # 停牌
            out.append({"code": str(x.get("f12")), "name": x.get("f14"), "price": p, "pct": _num(x.get("f3")),
                        "vol": _num(x.get("f5")), "amount": _num(x.get("f6")) or 0, "turnover": _num(x.get("f8")),
                        "vr": _num(x.get("f10")), "high": _num(x.get("f15")), "low": _num(x.get("f16")),
                        "open": _num(x.get("f17")), "prev": pc, "mv": _num(x.get("f20")),
                        "fmv": _num(x.get("f21")), "pct60": _num(x.get("f24")), "main_net": _num(x.get("f62"))})
        return out

    def boards(self, kind: str) -> list[dict]:
        fs = {"industry": "m:90+t:2", "concept": "m:90+t:3"}[kind]
        rows = self.clist(fs, "f3,f6,f12,f14,f62,f104,f105,f128,f136,f140", fid="f62",
                          name=f"东财{'行业' if kind == 'industry' else '概念'}板块")
        return [{"code": x.get("f12"), "name": x.get("f14"), "pct": _num(x.get("f3")),
                 "amount": _num(x.get("f6")), "main_net": _num(x.get("f62")), "up": x.get("f104"),
                 "down": x.get("f105"), "leader": x.get("f128"), "leader_pct": _num(x.get("f136"))}
                for x in rows]

    def indices(self) -> list[dict]:
        t0 = time.time()
        secids = "1.000001,0.399001,0.399006,1.000688,1.000300,1.000852,0.899050"
        r = self._get("https://push2.eastmoney.com/api/qt/ulist.np/get",
                      {"fltt": 2, "secids": secids, "fields": "f2,f3,f4,f6,f12,f14"})
        diff = ((r.json() or {}).get("data") or {}).get("diff") or []
        self._mark("东财指数", len(diff), t0)
        return [{"code": x.get("f12"), "name": x.get("f14"), "price": _num(x.get("f2")),
                 "pct": _num(x.get("f3")), "amount": _num(x.get("f6"))} for x in diff]

    # ---- 东财被限流时的备用：腾讯行情 ----
    def spot_tx(self, codes: list[str]) -> list[dict]:
        """全市场行情（腾讯，60 只一批）。没有 60 日涨幅和主力净流入"""
        from .srcs import fnum, tx_code, tx_quotes
        t0 = time.time()
        q = {}
        for i in range(0, len(codes), 600):
            q.update(tx_quotes(self.s, [tx_code(c) for c in codes[i:i + 600]], timeout=15))
            time.sleep(0.2)
        out = []
        for f in q.values():
            p, pc = fnum(f[3]), fnum(f[4])
            if not p or not pc or (fnum(f[6]) or 0) == 0:
                continue  # 停牌
            out.append({"code": f[2], "name": f[1], "price": p, "pct": fnum(f[32]), "vol": fnum(f[6]),
                        "amount": (fnum(f[37]) or 0) * 1e4, "turnover": fnum(f[38]), "vr": fnum(f[49]) if len(f) > 49 else None,
                        "high": fnum(f[33]), "low": fnum(f[34]), "open": fnum(f[5]), "prev": pc,
                        "mv": (fnum(f[45]) or 0) * 1e8 if len(f) > 45 else None,
                        "fmv": (fnum(f[44]) or 0) * 1e8 if len(f) > 44 else None, "pct60": None, "main_net": None})
        self._mark("腾讯全市场行情（东财备用）", len(out), t0)
        return out

    def indices_tx(self) -> list[dict]:
        from .srcs import fnum, tx_quotes
        t0 = time.time()
        q = tx_quotes(self.s, ["sh000001", "sz399001", "sz399006", "sh000688", "sh000300", "sh000852", "bj899050"])
        self._mark("腾讯指数（东财备用）", len(q), t0)
        return [{"code": f[2], "name": f[1], "price": fnum(f[3]), "pct": fnum(f[32]), "amount": (fnum(f[37]) or 0) * 1e4}
                for f in q.values()]

    # ---- 龙虎榜 ----
    def dc(self, report: str, d: date, columns: str = "ALL", sort: str = "SECURITY_CODE",
           name: str = "") -> list[dict]:
        t0 = time.time()
        ds = d.isoformat()
        out, page = [], 1
        while page <= 20:
            r = self._get("https://datacenter-web.eastmoney.com/api/data/v1/get",
                          {"sortColumns": sort, "sortTypes": "1", "pageSize": 500, "pageNumber": page,
                           "reportName": report, "columns": columns, "source": "WEB", "client": "WEB",
                           "filter": f"(TRADE_DATE>='{ds}')(TRADE_DATE<='{ds}')"})
            res = (r.json() or {}).get("result") or {}
            data = res.get("data") or []
            out += data
            if page >= (res.get("pages") or 1) or not data:
                break
            page += 1
        self._mark(name or report, len(out), t0)
        return out

    def rank(self) -> list[dict]:
        t0 = time.time()
        r = self.s.post("https://emappdata.eastmoney.com/stockrank/getAllCurrentList",
                        json={"appId": "appId01", "globalId": "786e4c21-70dc-435a-93bb-38",
                              "marketType": "", "pageNo": 1, "pageSize": 100}, timeout=self.timeout)
        data = (r.json() or {}).get("data") or []
        self._mark("东财人气榜", len(data), t0)
        return [{"code": str(x.get("sc", ""))[-6:], "rank": x.get("rk"), "change": x.get("rc")} for x in data]

    def ths_reasons(self, d: date) -> dict[str, dict]:
        """同花顺涨停原因：{code: {reason, high_days}}"""
        t0 = time.time()
        out, page = {}, 1
        headers = {"Referer": "https://data.10jqka.com.cn/datacenterph/limitup/limtupInfo.html"}
        while page <= 10:
            r = self._get("https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool",
                          {"page": page, "limit": 200,
                           "field": "199112,10,9001,330323,330324,330325,9002,330329,133971,133970,1968584,3475914,9003,9004",
                           "filter": "HS,GEM2STAR", "order_field": "330324", "order_type": 0,
                           "date": d.strftime("%Y%m%d")}, headers=headers, tries=2)
            data = (r.json() or {}).get("data") or {}
            info = data.get("info") or []
            for x in info:
                out[str(x.get("code"))] = {"reason": x.get("reason_type") or "", "high_days": x.get("high_days") or ""}
            total = ((data.get("page") or {}).get("total")) or 0
            if not info or len(out) >= total:
                break
            page += 1
        self._mark("同花顺涨停原因", len(out), t0)
        return out

    def safe(self, name, fn, *a, default=None):
        try:
            return fn(*a)
        except Exception as e:  # noqa: BLE001
            msg = f"{name}：{str(e)[:160]}"
            log.warning("复盘取数失败 %s", msg)
            self.errors.append(msg)
            return default


def _num(v):
    if v is None or v == "-" or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _hms(v) -> str:
    """东财封板时间 93005 → 09:30:05"""
    try:
        s = f"{int(v):06d}"
        return f"{s[:2]}:{s[2:4]}:{s[4:]}"
    except (TypeError, ValueError):
        return ""


def _yi(v) -> float | None:
    return None if v is None else round(v / 1e8, 2)


def _is_st(name: str) -> bool:
    return "ST" in (name or "").upper()


# ============================== 计算 ==============================
def norm_pool(pool: list[dict], kind: str) -> list[dict]:
    out = []
    for x in pool:
        tj = x.get("zttj") or {}
        out.append({
            "code": str(x.get("c")), "name": x.get("n"), "pct": _num(x.get("zdp")),
            "price": round((_num(x.get("p")) or 0) / 1000, 2),
            "amount": _num(x.get("amount")), "fmv": _num(x.get("ltsz")), "mv": _num(x.get("tshare")),
            "turnover": _num(x.get("hs")), "fund": _num(x.get("fund")),
            "first_time": _hms(x.get("fbt") or x.get("yfbt")), "last_time": _hms(x.get("lbt")),
            "breaks": x.get("zbc") or 0,
            "boards": int(x.get("lbc") or x.get("ylbc") or x.get("days") or 1) if kind != "zb" else 0,
            "zt_days": tj.get("days"), "zt_count": tj.get("ct"),
            "industry": x.get("hybk") or "其他",
        })
    return out


def sector_of(s: dict, reasons: dict) -> str:
    """题材：优先用同花顺涨停原因的第一个关键词，没有就用东财行业"""
    r = (reasons.get(s["code"]) or {}).get("reason") or ""
    first = r.replace("＋", "+").replace("、", "+").split("+")[0].strip()
    return first or s["industry"]


def temperature(zt_n, zb_rate, max_b, promo, loss_n) -> dict:
    """情绪温度 0–100：5 项各 0–20 分（阈值为经验值，页面上会写明）"""
    def lin(v, lo, hi):
        if v is None:
            return 0.0
        return max(0.0, min(20.0, (v - lo) / (hi - lo) * 20))
    parts = {
        "涨停数量": lin(zt_n, 20, 100),
        "封板质量": lin(None if zb_rate is None else -zb_rate, -50, -10),
        "连板高度": lin(max_b, 2, 7),
        "晋级动能": lin(promo, 10, 40),
        "亏钱效应": lin(None if loss_n is None else -loss_n, -40, -3),
    }
    parts = {k: round(v, 1) for k, v in parts.items()}
    return {"score": round(sum(parts.values())), "parts": parts}


def phase(score: int, prev: list[dict]) -> str:
    prev_score = prev[-1]["temp"] if prev else None
    if score >= 75:
        return "高潮"
    if score < 25:
        return "冰点"
    if prev_score is not None:
        if prev_score - score >= 15 and score < 55:
            return "退潮"
        if score - prev_score >= 10 and prev_score < 40:
            return "修复"
        if score - prev_score >= 5 and score >= 40:
            return "发酵"
        if prev_score - score >= 8:
            return "退潮"
    return "混沌"


PHASE_HINT = {
    "冰点": "亏钱效应极端，管住手；等跌停减少、炸板股反包这类修复信号",
    "退潮": "高位断板、跌停扩散，不接高位，不打板",
    "混沌": "方向不明，轻仓试错，只做最强的主线",
    "修复": "亏钱效应收敛，可以小仓位试主线核心",
    "发酵": "梯队完整、晋级率回升，资金敢接力，主线可以跟",
    "高潮": "全面高潮往往是分歧的前夜，盈利票逢高兑现，不追后排",
}


def compute(d: date, prev_day: date, raw: dict, history: list[dict], fii_code: str = "601138") -> dict:
    reasons = raw.get("reasons") or {}
    zt = norm_pool(raw.get("zt") or [], "zt")
    yzt = norm_pool(raw.get("yzt") or [], "yzt")
    zb = norm_pool(raw.get("zb") or [], "zb")
    dt = norm_pool(raw.get("dt") or [], "dt")
    spot = raw.get("spot") or []
    spot_by = {s["code"]: s for s in spot}
    for s in zt:
        s["sector"] = sector_of(s, reasons)
        s["reason"] = (reasons.get(s["code"]) or {}).get("reason", "")
    for s in dt + zb + yzt:
        s["sector"] = s["industry"]
    prev = [h for h in history if h["date"] < d.isoformat()][-5:]

    # ---------------- 情绪地图 ----------------
    zt_n = len(zt)
    zt_real = [s for s in zt if not _is_st(s["name"])]
    zb_rate = round(len(zb) / (zt_n + len(zb)) * 100, 1) if (zt_n + len(zb)) else None
    y_pcts = [s["pct"] for s in yzt if s["pct"] is not None]
    yzt_avg = round(statistics.mean(y_pcts), 2) if y_pcts else None
    yzt_up = round(sum(p > 0 for p in y_pcts) / len(y_pcts) * 100, 1) if y_pcts else None
    y_high = [s["pct"] for s in yzt if s["boards"] >= 2 and s["pct"] is not None]
    yzt_high_avg = round(statistics.mean(y_high), 2) if y_high else None

    ladder = defaultdict(list)
    for s in zt:
        ladder[s["boards"]].append(s)
    max_b = max(ladder) if ladder else 0
    ladder_rows = []
    for b in sorted(ladder, reverse=True):
        for s in sorted(ladder[b], key=lambda x: x["first_time"] or "99"):
            ladder_rows.append({"boards": b, "code": s["code"], "name": s["name"], "sector": s["sector"],
                                "reason": s["reason"], "first_time": s["first_time"], "breaks": s["breaks"],
                                "industry": s["industry"], "pct": s["pct"],
                                "stat": f"{s['zt_days']}天{s['zt_count']}板" if s.get("zt_days") else "",
                                "fund_yi": _yi(s["fund"]), "turnover": s["turnover"], "fmv_yi": _yi(s["fmv"])})
    gaps = [b for b in range(2, max_b) if not ladder.get(b)]

    # 晋级率：昨天 k 板 → 今天 k+1 板
    zt_codes = {s["code"]: s for s in zt}
    y_by_b = defaultdict(list)
    for s in yzt:
        y_by_b[s["boards"]].append(s)
    promo_rows = []
    for k in sorted(y_by_b):
        ys = y_by_b[k]
        up = [s for s in ys if s["code"] in zt_codes]
        promo_rows.append({"level": f"{k}进{k + 1}", "yesterday": len(ys), "today": len(up),
                           "rate": round(len(up) / len(ys) * 100, 1) if ys else None,
                           "names": "、".join(s["name"] for s in up[:8])})
    promo_total = round(sum(r["today"] for r in promo_rows) / len(yzt) * 100, 1) if yzt else None

    # 板块涨停潮与结构
    sec = defaultdict(list)
    for s in zt:
        sec[s["sector"]].append(s)
    sector_rows = []
    for name, ss in sorted(sec.items(), key=lambda kv: (-len(kv[1]), -max(x["boards"] for x in kv[1]))):
        leader = sorted(ss, key=lambda x: (-x["boards"], x["first_time"] or "99"))[0]
        core = sorted(ss, key=lambda x: -(x["fmv"] or 0))[0]
        y_in = [s for s in yzt if (s["code"] in zt_codes and zt_codes[s["code"]]["sector"] == name)
                or s["sector"] == name]
        sector_rows.append({
            "sector": name, "count": len(ss), "strong": len(ss) >= 3, "max_boards": leader["boards"],
            "leader": f"{leader['name']}（{leader['boards']}板 {leader['first_time'][:5]}）",
            "core": f"{core['name']}（流通{_yi(core['fmv'])}亿）" if core is not leader else "—",
            "followers": "、".join(x["name"] for x in ss if x is not leader and x is not core)[:80],
            "structure": "完整" if len(ss) >= 3 and leader["boards"] >= 2 else ("一日游风险" if len(ss) == 1 else "一般"),
        })

    # 市场宽度
    pcts = [s["pct"] for s in spot if s["pct"] is not None]
    breadth = {
        "up": sum(p > 0 for p in pcts), "down": sum(p < 0 for p in pcts), "flat": sum(p == 0 for p in pcts),
        "up5": sum(p >= 5 for p in pcts), "down5": sum(p <= -5 for p in pcts),
        "median_pct": round(statistics.median(pcts), 2) if pcts else None,
        "amount_yi": round(sum(s["amount"] for s in spot) / 1e8),
    }
    if not spot:  # 补历史日期时没有全市场行情
        breadth = {k: None for k in breadth}

    # ---------------- 风险地图 ----------------
    damian = []
    y_codes = {s["code"]: s for s in yzt}
    for code, y in y_codes.items():
        sp = spot_by.get(code)
        pct = sp["pct"] if sp else y["pct"]
        if pct is not None and pct <= -5:
            damian.append({"code": code, "name": y["name"], "type": "昨日涨停今大跌" if pct > -9.5 else "昨日涨停今跌停",
                           "pct": pct, "drawdown": None, "sector": y["sector"], "boards_yday": y["boards"]})
    seen = {x["code"] for x in damian}
    for s in spot:
        if s["code"] in seen or not s["high"] or not s["prev"]:
            continue
        dd = (s["high"] - s["price"]) / s["prev"] * 100
        if dd >= 10:
            damian.append({"code": s["code"], "name": s["name"], "type": "冲高回落≥10%", "pct": s["pct"],
                           "drawdown": round(dd, 1), "sector": "", "boards_yday": None})
    for x in damian:
        if not x["sector"]:
            x["sector"] = next((p["sector"] for p in dt if p["code"] == x["code"]), "")
    damian.sort(key=lambda x: x["pct"] or 0)

    dt_rows = []
    for s in sorted(dt, key=lambda x: x["pct"] or 0):
        sp = spot_by.get(s["code"]) or {}
        tags = []
        if (s["zt_count"] or 0) >= 2 or (sp.get("pct60") or 0) >= 50:
            tags.append("高位补跌")
        if s["code"] in y_codes:
            tags.append("昨日涨停")
        if _is_st(s["name"]):
            tags.append("ST")
        dt_rows.append({"code": s["code"], "name": s["name"], "sector": s["sector"], "pct": s["pct"],
                        "amount_yi": _yi(s["amount"]), "turnover": s["turnover"], "boards": s["boards"],
                        "pct60": sp.get("pct60"), "tags": "、".join(tags)})
    dt_sector = Counter(s["sector"] for s in dt if not _is_st(s["name"]))
    dt_common = [{"sector": k, "count": v} for k, v in dt_sector.most_common(8)]

    # 退潮警报：前几天的热门题材今天出现 ≥2 只跌停或大面
    hot_recent = Counter()
    for h in prev[-3:]:
        for t in h.get("top_sectors", []):
            hot_recent[t["sector"]] += t["count"]
    bad_sector = Counter(x["sector"] for x in dt_rows if "ST" not in x["tags"])
    bad_sector.update(x["sector"] for x in damian if x["sector"] and x["code"] not in {d_["code"] for d_ in dt_rows})
    alerts = []
    for name, n in bad_sector.items():
        if n >= 2 and (hot_recent.get(name) or 0) >= 3:
            alerts.append({"level": "警报", "text": f"前几天的热门题材「{name}」今天出现 {n} 只跌停/大面，可能是退潮开始"})
    loss_n = len([x for x in dt_rows if "ST" not in x["tags"]]) + len(damian)
    prev_loss = prev[-1].get("loss") if prev else None
    loss_trend = None
    if prev_loss is not None:
        loss_trend = "扩散" if loss_n > prev_loss * 1.2 + 2 else ("收敛" if loss_n < prev_loss * 0.8 - 2 else "持平")
        if loss_trend == "扩散":
            alerts.append({"level": "提醒", "text": f"亏钱效应扩散：跌停+大面 {loss_n} 只（昨天 {prev_loss}），管住手"})
        elif loss_trend == "收敛":
            alerts.append({"level": "机会", "text": f"亏钱效应收敛：跌停+大面 {loss_n} 只（昨天 {prev_loss}），可以留意出手时机"})
    if gaps:
        alerts.append({"level": "提醒", "text": f"连板梯队断层：缺 {'、'.join(f'{g}板' for g in gaps)}，高位股可能孤立"})
    if yzt_avg is not None and yzt_avg < 0:
        alerts.append({"level": "提醒", "text": f"昨日涨停今天平均 {yzt_avg}%，市场在杀接力，打板谨慎"})

    # ---------------- 资金地图 ----------------
    top20 = sorted(spot, key=lambda s: -s["amount"])[:20]
    top20_rows = [{"rank": i + 1, "code": s["code"], "name": s["name"], "pct": s["pct"],
                   "amount_yi": _yi(s["amount"]), "main_net_yi": _yi(s["main_net"])} for i, s in enumerate(top20)]
    t_up = sum((s["pct"] or 0) > 0 for s in top20)
    t_avg = round(statistics.mean([s["pct"] or 0 for s in top20]), 2) if top20 else None
    if t_avg is None:
        big_vs_small = ""
    elif t_avg > (breadth["median_pct"] or 0) + 0.5 and t_up >= 12:
        big_vs_small = "大票强：成交额前 20 多数上涨，机构资金在进场，偏趋势行情"
    elif t_avg < (breadth["median_pct"] or 0) - 0.5 and t_up <= 8:
        big_vs_small = "大票弱、小票折腾：存量博弈，快进快出"
    else:
        big_vs_small = "大小票分化不明显"

    lhb = raw.get("lhb") or []
    org = {str(x.get("SECURITY_CODE")): x for x in raw.get("lhb_org") or []}
    seats_buy = raw.get("lhb_buy") or []
    seats_sell = raw.get("lhb_sell") or []
    seat_net = defaultdict(lambda: {"buy": 0.0, "sell": 0.0, "stocks": set()})
    stock_seat = defaultdict(lambda: Counter())
    for rows, side in ((seats_buy, "buy"), (seats_sell, "sell")):
        for x in rows:
            nm = x.get("OPERATEDEPT_NAME") or ""
            code = str(x.get("SECURITY_CODE"))
            b, s_ = _num(x.get("BUY")) or 0, _num(x.get("SELL")) or 0
            key = (code, nm, side)
            if key in stock_seat[code]:
                continue
            stock_seat[code][key] = 1
            seat_net[nm]["buy"] += b
            seat_net[nm]["sell"] += s_
            seat_net[nm]["stocks"].add(code)
    lhb_rows, done = [], set()
    for x in lhb:
        code = str(x.get("SECURITY_CODE"))
        if code in done:
            continue
        done.add(code)
        o = org.get(code) or {}
        inst_net = _num(o.get("NET_BUY_AMT"))
        names = {k[1] for k in stock_seat.get(code, {})}
        kinds = Counter(seat_kind(n) for n in names)
        if inst_net is not None and abs(inst_net) >= 3e7:
            who = "机构主导" if inst_net > 0 else "机构出货"
        elif kinds.get("游资") or kinds.get("拉萨"):
            who = "游资主导"
        elif kinds.get("北向"):
            who = "北向参与"
        else:
            who = "—"
        lhb_rows.append({"code": code, "name": x.get("SECURITY_NAME_ABBR"), "pct": _num(x.get("CHANGE_RATE")),
                         "net_yi": _yi(_num(x.get("BILLBOARD_NET_AMT"))), "inst_net_yi": _yi(inst_net),
                         "who": who, "reason": (x.get("EXPLANATION") or x.get("EXPLAIN") or "")[:40]})
    lhb_rows.sort(key=lambda r: -(r["net_yi"] or 0))
    seat_rows = sorted(({"seat": n, "kind": seat_kind(n), "net_yi": _yi(v["buy"] - v["sell"]),
                         "stocks": len(v["stocks"])} for n, v in seat_net.items()),
                       key=lambda r: -(r["net_yi"] or 0))
    seat_rows = [r for r in seat_rows if r["kind"] != "机构"][:12]

    # 板块晋级率
    sec_promo = []
    by_sec_y = defaultdict(list)
    for s in yzt:
        by_sec_y[s["sector"]].append(s)
    for name, ys in by_sec_y.items():
        if len(ys) < 2:
            continue
        up = [s for s in ys if s["code"] in zt_codes]
        sec_promo.append({"sector": name, "yesterday": len(ys), "today": len(up),
                          "rate": round(len(up) / len(ys) * 100, 1),
                          "verdict": "有接力" if len(up) / len(ys) >= 0.4 else ("一日游" if not up else "分歧")})
    sec_promo.sort(key=lambda r: (-r["rate"], -r["yesterday"]))

    flows = []
    for kind, rows in (("行业", raw.get("industry") or []), ("概念", raw.get("concept") or [])):
        rows = [r for r in rows if r["main_net"] is not None and not _junk_concept(r["name"])]
        for r in sorted(rows, key=lambda r: -r["main_net"])[:8]:
            flows.append({**r, "kind": kind, "dir": "流入", "main_net_yi": _yi(r["main_net"])})
        for r in sorted(rows, key=lambda r: r["main_net"])[:5]:
            flows.append({**r, "kind": kind, "dir": "流出", "main_net_yi": _yi(r["main_net"])})

    # ---------------- 温度与阶段 ----------------
    temp = temperature(len(zt_real), zb_rate, max_b, promo_total, loss_n)
    ph = phase(temp["score"], prev)

    # ---------------- 重点票候选 ----------------
    picks = []
    used = set()

    def add(kind, s, why):
        if s["code"] in used:
            return
        used.add(s["code"])
        sp = spot_by.get(s["code"]) or {}
        picks.append({"type": kind, "code": s["code"], "name": s["name"], "pct": sp.get("pct", s.get("pct")),
                      "sector": s.get("sector") or "", "why": why})

    strong = [r["sector"] for r in sector_rows if r["strong"]][:3]
    for name in strong[:2]:
        first = sorted([s for s in zt if s["sector"] == name and not _is_st(s["name"])],
                       key=lambda x: x["first_time"] or "99")
        if first:
            add("日内龙头", first[0], f"{name} 板块第一个封板（{first[0]['first_time'][:5]}）")
    big = [s for s in spot if (s["fmv"] or 0) >= 2e10 and s["pct"] is not None and s["code"] not in zt_codes]
    if (breadth["median_pct"] or 0) < 0:
        for s in sorted(big, key=lambda s: -s["pct"])[:2]:
            add("避风港", s, f"大盘中位数 {breadth['median_pct']}% 时逆势 {s['pct']}%（流通 {_yi(s['fmv'])} 亿）")
    else:
        top_amt = sorted(spot, key=lambda s: -s["amount"])[:300]
        cand = [s for s in top_amt if s["code"] not in zt_codes and (s["pct"] or 0) > 0 and s["high"]
                and s["prev"] and (s["high"] - s["price"]) / s["prev"] * 100 < 1.5]
        for s in sorted(cand, key=lambda s: -s["pct"])[:2]:
            add("避风港", s, f"成交额前 300 里收在最高价附近（{s['pct']}%），抗分歧")
    fz = [s for s in zt if s["boards"] == 1 and (s["zt_count"] or 0) >= 2 and (s["zt_days"] or 99) <= 7
          and not _is_st(s["name"])]
    for s in sorted(fz, key=lambda x: x["first_time"] or "99")[:2]:
        add("弱转强", s, f"断板后反包（{s['zt_days']}天{s['zt_count']}板），{s['first_time'][:5]} 封板")
    nb = []
    for s in zt:
        sp = spot_by.get(s["code"]) or {}
        if s["boards"] == 1 and (s["zt_count"] or 1) == 1 and not _is_st(s["name"]) \
                and (sp.get("pct60") if sp.get("pct60") is not None else 99) <= 15 and (sp.get("vr") or 0) >= 2:
            nb.append((s, sp))
    for s, sp in sorted(nb, key=lambda t: -(t[1].get("vr") or 0))[:2]:
        add("新突破", s, f"低位首板（60 日涨幅 {sp.get('pct60')}%），量比 {sp.get('vr')}")

    # ---------------- 明日观察清单（规则生成，供你修改）----------------
    plan = []
    for name in strong[:3]:
        plan.append({"kind": "跟踪板块", "text": f"{name}：今天 {len(sec[name])} 只涨停，看明天晋级率和龙头能否继续"})
    if ladder_rows:
        top = ladder_rows[0]
        plan.append({"kind": "看开盘", "text": f"最高板 {top['name']}（{top['boards']}板）：高开封住=情绪延续；低开/断板=高位风险"})
    plan.append({"kind": "多看两眼", "text": "昨日涨停股竞价普遍高开、炸板股反包、跌停家数减少"})
    plan.append({"kind": "需要谨慎", "text": "高位股集体低开、前排跌停、昨日涨停平均收益转负"})
    for a in alerts:
        if a["level"] == "警报":
            plan.append({"kind": "需要谨慎", "text": a["text"]})

    # ---------------- 关注个股 ----------------
    fii = spot_by.get(fii_code) or {}
    amt_rank = next((i + 1 for i, s in enumerate(sorted(spot, key=lambda s: -s["amount"])) if s["code"] == fii_code), None)
    rank_map = {r["code"]: r for r in raw.get("rank") or []}
    fii_row = {"code": fii_code, "name": fii.get("name") or fii_code, "price": fii.get("price"),
               "pct": fii.get("pct"), "amount_yi": _yi(fii.get("amount")), "amount_rank": amt_rank,
               "main_net_yi": _yi(fii.get("main_net")), "turnover": fii.get("turnover"),
               "popularity_rank": (rank_map.get(fii_code) or {}).get("rank"),
               "on_lhb": any(r["code"] == fii_code for r in lhb_rows),
               "vs_median": None if fii.get("pct") is None or breadth["median_pct"] is None
               else round(fii["pct"] - breadth["median_pct"], 2)}

    popular = []
    for r in (raw.get("rank") or [])[:30]:
        sp = spot_by.get(r["code"]) or {}
        popular.append({"rank": r["rank"], "code": r["code"], "name": sp.get("name", r["code"]), "pct": sp.get("pct"),
                        "zt": r["code"] in zt_codes, "change": r["change"]})

    summary = {
        "date": d.isoformat(), "prev_date": prev_day.isoformat(),
        "zt": zt_n, "zt_real": len(zt_real), "dt": len(dt), "zb": len(zb), "zb_rate": zb_rate,
        "yzt_count": len(yzt), "yzt_avg": yzt_avg, "yzt_up_ratio": yzt_up, "yzt_high_avg": yzt_high_avg,
        "max_boards": max_b, "max_name": "、".join(s["name"] for s in ladder.get(max_b, [])[:3]),
        "gaps": "、".join(f"{g}板" for g in gaps) or "无", "promo": promo_total,
        "temp": temp["score"], "phase": ph, "phase_hint": PHASE_HINT[ph],
        "up": breadth["up"], "down": breadth["down"], "up5": breadth["up5"], "down5": breadth["down5"],
        "median_pct": breadth["median_pct"], "amount_yi": breadth["amount_yi"],
        "top20_up": t_up, "top20_avg": t_avg, "big_vs_small": big_vs_small,
        "loss": loss_n, "loss_trend": loss_trend or "—", "damian": len(damian),
        "strong_sectors": len([r for r in sector_rows if r["strong"]]),
        "lhb_count": len(lhb_rows), "lhb_ready": bool(lhb),
    }
    history_row = {**{k: summary[k] for k in ("date", "zt", "zt_real", "dt", "zb_rate", "yzt_avg", "max_boards",
                                              "promo", "temp", "phase", "up", "down", "amount_yi", "loss",
                                              "top20_avg", "median_pct")},
                   "fii_pct": fii_row["pct"], "fii_price": fii_row["price"],
                   "top_sectors": [{"sector": r["sector"], "count": r["count"]} for r in sector_rows[:5]]}

    return {
        "version": VERSION, "summary": summary, "temp_parts": [{"item": k, "score": v} for k, v in temp["parts"].items()],
        "indices": raw.get("indices") or [], "ladder": ladder_rows, "promotion": promo_rows,
        "sectors": sector_rows[:20], "top20": top20_rows, "lhb": lhb_rows[:40], "seats": seat_rows,
        "sector_promo": sec_promo[:15], "flows": flows, "dt": dt_rows, "dt_common": dt_common,
        "damian": damian[:40], "alerts": alerts,
        "zb_rows": [{"time": s["first_time"][:5], "name": s["name"], "code": s["code"], "pct": s["pct"], "sector": s["industry"],
                     "industry": s["industry"], "breaks": s["breaks"], "fmv_yi": _yi(s["fmv"]), "turnover": s["turnover"]} for s in zb], "picks": picks[:8], "plan": plan, "fii": fii_row,
        "popular": popular, "history_row": history_row,
    }


def seat_kind(name: str) -> str:
    n = name or ""
    if "机构专用" in n:
        return "机构"
    if "股通专用" in n:
        return "北向"
    if "拉萨" in n:
        return "拉萨"
    if "量化" in n:
        return "量化"
    return "游资"


def _junk_concept(name: str) -> bool:
    return any(k in (name or "") for k in ("昨日", "融资融券", "标准普尔", "富时罗素", "MSCI", "深股通", "沪股通",
                                           "预盈", "预增", "机构重仓", "QFII", "社保", "基金重仓", "HS300", "上证",
                                           "最近多板", "连板", "涨停", "首板", "破净", "转债标的"))


# ============================== 舆情（读本地数据库）==============================
def sentiment(db, cfg, d: date) -> dict:
    """当天采到的信息：各来源条数、红黄事件、雪球 / 飞书整理摘录"""
    from .timeutil import BJ
    start = int(datetime(d.year, d.month, d.day, 0, 0, tzinfo=BJ).timestamp())
    end = start + 86400
    out = {"sources": [], "events": [], "xueqiu": "", "feishu": "", "impact": []}
    try:
        for r in db.q("SELECT source, COUNT(*) n, SUM(level='red') red, SUM(level='yellow') yellow, "
                      "SUM(impact='利好') good, SUM(impact='利空') bad FROM items WHERE ts BETWEEN ? AND ? "
                      "GROUP BY source ORDER BY n DESC", (start, end)):
            out["sources"].append({"source": SRC_NAME.get(r["source"], r["source"]), "count": r["n"],
                                   "red": r["red"] or 0, "yellow": r["yellow"] or 0,
                                   "good": r["good"] or 0, "bad": r["bad"] or 0})
        for r in db.q("SELECT title, summary, level, impact, credibility, source_count, first_ts FROM events "
                      "WHERE last_ts BETWEEN ? AND ? AND level IN ('red','yellow') "
                      "ORDER BY CASE level WHEN 'red' THEN 0 ELSE 1 END, source_count DESC LIMIT 15", (start, end)):
            out["events"].append({"level": {"red": "🔴", "yellow": "🟡"}.get(r["level"], r["level"]),
                                  "title": r["title"], "summary": (r["summary"] or "")[:120],
                                  "impact": r["impact"] or "", "cred": r["credibility"] or "",
                                  "sources": r["source_count"] or 1,
                                  "time": datetime.fromtimestamp(r["first_ts"] or start, BJ).strftime("%H:%M")})
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)[:120]
    rep = Path(cfg.data_dir) / "reports"
    for key, pat in (("xueqiu", "xueqiu"), ("feishu", "feishu")):
        files = sorted(rep.glob(f"{d.isoformat()}_{pat}_*.md")) or sorted(rep.glob(f"*_{pat}_*.md"))[-1:]
        if files:
            out[key] = files[-1].read_text(encoding="utf-8")[:1800]
            out[key + "_file"] = files[-1].name
    return out


SRC_NAME = {"feishu": "飞书群", "xueqiu": "雪球", "x": "X", "tech_news": "科技新闻", "announcement": "公告",
            "sse_qa": "e互动", "anomaly": "行情异动"}


# ============================== 主流程 ==============================
def fetch_all(d: date, prev_day: date, with_lhb: bool = True, cfg=None) -> tuple[dict, Fetcher]:
    f = Fetcher()
    raw = {
        "zt": f.safe("涨停池", f.pool, "zt", d, default=[]),
        "yzt": f.safe("昨日涨停池", f.pool, "yzt", d, default=[]),
        "zb": f.safe("炸板池", f.pool, "zb", d, default=[]),
        "dt": f.safe("跌停池", f.pool, "dt", d, default=[]),
    }
    # 涨停原因：优先用 tushare 的开盘啦涨停榜，没有时再试同花顺
    tsr = {}
    if cfg is not None:
        try:
            from . import fupan_ts
            tsr = fupan_ts.fetch(cfg, d, f)
        except Exception as e:  # noqa: BLE001
            f.errors.append(f"tushare：{str(e)[:120]}")
    raw["ts"] = tsr
    if tsr.get("kpl"):
        from . import fupan_ts
        raw["reasons"] = fupan_ts.reasons(tsr["kpl"])
    else:
        raw["reasons"] = f.safe("同花顺涨停原因", f.ths_reasons, d, default={})
    from .timeutil import now_bj
    if d == now_bj().date():  # 全市场行情、板块、人气榜只有当天的，补历史日期时跳过
        raw["spot"] = f.safe("全市场行情", f.spot, default=[])
        raw["industry"] = f.safe("行业板块", f.boards, "industry", default=[])
        raw["concept"] = f.safe("概念板块", f.boards, "concept", default=[])
        raw["indices"] = f.safe("指数", f.indices, default=[])
        raw["rank"] = f.safe("人气榜", f.rank, default=[])
        # 东财被限流时，全市场行情和指数改用腾讯补上（成交额、涨跌家数、关注个股收盘都靠它）
        if not raw["spot"] and cfg is not None:
            try:
                bp = Path(cfg.data_dir) / "fupan" / "basics.json"
                codes = [c for c in json.loads(bp.read_text(encoding="utf-8")) if c[:1].isdigit()] if bp.exists() else []
                if codes:
                    raw["spot"] = f.safe("全市场行情（腾讯备用）", f.spot_tx, codes, default=[])
            except Exception as e:  # noqa: BLE001
                f.errors.append(f"腾讯备用行情：{str(e)[:100]}")
        if not raw["indices"]:
            raw["indices"] = f.safe("指数（腾讯备用）", f.indices_tx, default=[])
        for k, label in (("spot", "全市场行情："), ("indices", "指数：")):  # 备用补上了就不算失败
            if raw[k]:
                f.errors = [e for e in f.errors if not e.startswith(label)]
    if with_lhb:
        raw["lhb"] = f.safe("龙虎榜", f.dc, "RPT_DAILYBILLBOARD_DETAILSNEW", d, default=[])
        raw["lhb_org"] = f.safe("机构买卖", f.dc, "RPT_ORGANIZATION_TRADE_DETAILS", d, default=[])
        raw["lhb_buy"] = f.safe("营业部买入", f.dc, "RPT_BILLBOARD_DAILYDETAILSBUY", d, default=[])
        raw["lhb_sell"] = f.safe("营业部卖出", f.dc, "RPT_BILLBOARD_DAILYDETAILSSELL", d, default=[])
    return raw, f


def run(ctx, d: date | None = None, with_lhb: bool = True, narrate: bool = True) -> Path:
    from .timeutil import now_bj
    cfg, cal = ctx.cfg, ctx.cal
    d = d or now_bj().date()
    prev_day = cal.prev_trading_day(d)
    out_dir = Path(cfg.data_dir) / "fupan"
    out_dir.mkdir(parents=True, exist_ok=True)
    hist_p = out_dir / "history.json"
    history = json.loads(hist_p.read_text(encoding="utf-8")) if hist_p.exists() else []

    t0 = time.time()
    raw, f = fetch_all(d, prev_day, with_lhb, cfg)
    (out_dir / "raw").mkdir(exist_ok=True)
    (out_dir / "raw" / f"{d.isoformat()}.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    res = compute(d, prev_day, raw, history, stock.code(cfg))
    res["sentiment"] = sentiment(ctx.db, cfg, d)
    try:
        from . import fupan_ts
        fupan_ts.enrich(res, raw.get("ts") or {}, cfg, d, prev_day)
    except Exception as e:  # noqa: BLE001
        f.errors.append(f"tushare 增强：{str(e)[:120]}")
    res["meta"] = {"generated_at": now_bj().strftime("%Y-%m-%d %H:%M"), "seconds": round(time.time() - t0, 1),
                   "sources": [{"source": k, **v} for k, v in f.sources.items()], "errors": f.errors}
    if narrate:
        res["narrative"] = narrative(ctx, res)
    res["texts"] = texts(cfg, d, res)

    row = res.pop("history_row")
    history = [h for h in history if h["date"] != row["date"]] + [row]
    history.sort(key=lambda h: h["date"])
    history = history[-250:]
    res["history"] = history
    text = json.dumps(res, ensure_ascii=False)
    (out_dir / f"{d.isoformat()}.json").write_text(text, encoding="utf-8")
    (out_dir / "latest.json").write_text(text, encoding="utf-8")
    hist_p.write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")
    log.info("三图复盘完成 %s：涨停 %s 跌停 %s 温度 %s（%s），用时 %.0f 秒，失败 %d 项",
             d, res["summary"]["zt"], res["summary"]["dt"], res["summary"]["temp"], res["summary"]["phase"],
             time.time() - t0, len(f.errors))
    return out_dir / f"{d.isoformat()}.json"


def refresh(ctx, d: date, with_ai: bool = True) -> Path:
    """对已生成的某天三图数据：补写 AI 结论（with_ai）并刷新长文字（收盘 / 开盘分析等），不重新取数"""
    out_dir = Path(ctx.cfg.data_dir) / "fupan"
    p = out_dir / f"{d.isoformat()}.json"
    res = json.loads(p.read_text(encoding="utf-8"))
    if with_ai:
        res["narrative"] = narrative(ctx, res) or res.get("narrative", "")
    res["texts"] = texts(ctx.cfg, d, res)
    text = json.dumps(res, ensure_ascii=False)
    p.write_text(text, encoding="utf-8")
    lp = out_dir / "latest.json"
    try:
        if json.loads(lp.read_text(encoding="utf-8")).get("summary", {}).get("date") == d.isoformat():
            lp.write_text(text, encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    log.info("三图复盘 %s 已刷新%s", d, "（补写 AI 结论）" if with_ai else "（长文字）")
    return p


def missing_texts(cfg, d: date, res: dict) -> bool:
    """有收盘 / 开盘分析文件，但数据里还没收进去"""
    have = {t.get("source") for t in res.get("texts") or []}
    ca = Path(cfg.data_dir) / "analysis"
    return any((ca / f"{d.isoformat()}_{n}.md").exists() and f"{d.isoformat()}_{n}.md" not in have
               for n in ("收盘分析", "开盘分析", "开盘初稿"))


def texts(cfg, d: date, res: dict) -> list[dict]:
    """看板上显示的长文字：三图结论、关注个股开盘 / 收盘分析、雪球和飞书整理"""
    out = []
    if res.get("narrative"):
        out.append({"kind": "三图结论", "source": "AI 根据上面的数字写", "text": res["narrative"]})
    ca = Path(cfg.data_dir) / "analysis"
    sn = stock.name(cfg)
    for name, label in (("收盘分析", f"{sn}收盘分析"), ("开盘分析", f"{sn}开盘分析"), ("开盘初稿", f"{sn}开盘初稿")):
        p = ca / f"{d.isoformat()}_{name}.md"
        if p.exists():
            out.append({"kind": label, "source": p.name, "text": p.read_text(encoding="utf-8")[:12000]})
    s = res.get("sentiment") or {}
    for key, label in (("xueqiu", "雪球整理"), ("feishu", "飞书群整理")):
        if s.get(key):
            out.append({"kind": label, "source": s.get(key + "_file", ""), "text": s[key]})
    return out


NARRATE_SYSTEM ="""你是 A 股短线复盘助手。根据给你的三张地图数据（情绪、资金、风险），用中文写 5 行以内的盘面结论：
1. 市场天气（热/冷，资金敢不敢接力）；2. 钱往哪流、谁在主导；3. 雷区在哪；4. 明天最该盯的 1–2 个信号。
只用数据里的数字和名字，不编造；不给买卖建议；不用 Markdown 标题。"""


def narrative(ctx, res: dict) -> str:
    try:
        brief = {k: res[k] for k in ("summary", "sectors", "promotion", "alerts", "sector_promo", "picks")}
        brief["sectors"] = brief["sectors"][:8]
        brief["flows"] = [{k: f[k] for k in ("kind", "dir", "name", "main_net_yi")} for f in res["flows"]][:16]
        brief["top20"] = res["top20"][:10]
        brief["lhb"] = res["lhb"][:10]
        brief["最强板块"] = (res.get("cpt") or [])[:6]
        brief["游资"] = (res.get("youzi_sum") or [])[:8]
        return ctx.kimi.chat(NARRATE_SYSTEM, "【数据】\n" + json.dumps(brief, ensure_ascii=False),
                             max_tokens=1200, purpose="report", task="fupan").strip()
    except Exception as e:  # noqa: BLE001
        log.warning("三图结论生成失败：%s", e)
        return ""
