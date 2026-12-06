"""三图复盘的 tushare 增强（中转接口，见 tushare_src.py；每分钟 ≤100 次，失败等 60 秒重试）

- 开盘啦涨停榜 kpl_list：每只涨停股的涨停原因（lu_desc）和题材（theme），用来按真实题材分板块
- 最强板块 limit_cpt_list：题材几天几板、连板家数、排名
- 游资每日明细 hm_detail：知名游资今天买卖了什么
- 同花顺热榜 ths_hot：人气排名和所属概念
- 次日验证：前一交易日的重点票候选今天表现如何
- backfill()：用涨跌停明细 + 日线回补历史每日摘要（情绪温度曲线、晋级率等有基准）
"""
from __future__ import annotations

import json
import logging
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

from . import stock
from .tushare_src import Tushare

log = logging.getLogger("fupan_ts")


def _c6(ts_code: str) -> str:
    return str(ts_code or "")[:6]


def _yi(v):
    return None if v is None else round(float(v) / 1e8, 2)


def fetch(cfg, d: date, f) -> dict:
    """取当天 tushare 增强数据；f 是 fupan.Fetcher（用它记录来源和错误）"""
    ts = Tushare(cfg)
    if not ts.enabled():
        return {}
    ds = d.strftime("%Y%m%d")
    out = {}
    for key, api, params, label in (
        ("kpl", "kpl_list", {"trade_date": ds, "tag": "涨停"}, "开盘啦涨停原因"),
        ("cpt", "limit_cpt_list", {"trade_date": ds}, "最强板块"),
        ("hm", "hm_detail", {"trade_date": ds}, "游资明细"),
        ("hot", "ths_hot", {"trade_date": ds, "market": "热股"}, "同花顺热榜"),
    ):
        import time as _t
        t0 = _t.time()
        rows = f.safe(f"tushare {label}", lambda a=api, p=params: ts.query(a, **p), default=None)
        if rows is not None:
            out[key] = rows
            f.sources[f"tushare {label}"] = {"rows": len(rows), "seconds": round(_t.time() - t0, 1), "note": ""}
    return out


def reasons(kpl: list[dict]) -> dict[str, dict]:
    out = {}
    for x in kpl or []:
        desc = (x.get("lu_desc") or "").strip()
        out[_c6(x.get("ts_code"))] = {"reason": desc, "theme": x.get("theme") or "", "status": x.get("status") or ""}
    return out


def enrich(res: dict, tsr: dict, cfg, d: date, prev_day: date):
    # 连板梯队：补上题材
    rs = reasons(tsr.get("kpl"))
    for r in res.get("ladder", []):
        x = rs.get(r["code"])
        if x:
            r["reason"] = x["reason"] + (f"｜{x['theme']}" if x["theme"] else "")
    # 最强板块
    res["cpt"] = [{"rank": x.get("rank"), "name": x.get("name"), "days": x.get("days"), "up_stat": x.get("up_stat"),
                   "cons_nums": int(x["cons_nums"]) if str(x.get("cons_nums") or "").isdigit() else x.get("cons_nums"),
                   "up_nums": x.get("up_nums"), "pct_chg": round(float(x["pct_chg"]), 2) if x.get("pct_chg") is not None else None}
                  for x in sorted(tsr.get("cpt") or [], key=lambda x: x.get("rank") or 99)][:20]
    # 题材涨停潮（开盘啦口径）
    th = Counter()
    for x in tsr.get("kpl") or []:
        if x.get("lu_desc"):
            th[x["lu_desc"].split("+")[0].strip()] += 1
    res["themes"] = [{"theme": k, "count": v} for k, v in th.most_common(15)]
    # 游资
    hm_all = tsr.get("hm") or []
    hm = [x for x in hm_all if "专用" not in (x.get("hm_name") or "")]  # 机构专用、沪/深股通专用不算游资
    res["youzi"] = sorted(({"hm_name": x.get("hm_name"), "name": x.get("ts_name"), "code": _c6(x.get("ts_code")),
                            "net_yi": _yi(x.get("net_amount")), "buy_yi": _yi(x.get("buy_amount")),
                            "sell_yi": _yi(x.get("sell_amount")), "orgs": x.get("hm_orgs")} for x in hm),
                          key=lambda r: -(r["net_yi"] or 0))[:60]
    agg = defaultdict(lambda: {"net": 0.0, "stocks": []})
    for x in hm:
        a = agg[x.get("hm_name")]
        a["net"] += float(x.get("net_amount") or 0)
        a["stocks"].append(f"{x.get('ts_name')}({_yi(x.get('net_amount'))})")
    res["youzi_sum"] = sorted(({"hm_name": k, "net_yi": _yi(v["net"]), "count": len(v["stocks"]),
                                "stocks": "、".join(v["stocks"][:6])} for k, v in agg.items()),
                              key=lambda r: -abs(r["net_yi"] or 0))[:25]
    by_code = defaultdict(list)
    for x in hm:
        by_code[_c6(x.get("ts_code"))].append(f"{x.get('hm_name')}{'买' if (x.get('net_amount') or 0) > 0 else '卖'}")
    for r in res.get("lhb", []):
        r["youzi"] = "、".join(by_code.get(r["code"], [])[:4])
        if r["youzi"] and r.get("who") in ("游资主导", "—"):
            r["who"] = "游资主导"
    # 同花顺热榜
    hot = []
    for x in sorted(tsr.get("hot") or [], key=lambda x: x.get("rank") or 999)[:30]:
        try:
            concept = "、".join(json.loads(x.get("concept") or "[]")[:3])
        except Exception:  # noqa: BLE001
            concept = str(x.get("concept") or "")[:30]
        hot.append({"rank": x.get("rank"), "name": x.get("ts_name"), "code": _c6(x.get("ts_code")),
                    "pct": x.get("pct_change"), "concept": concept, "reason": x.get("rank_reason") or ""})
    res["hot"] = hot
    # 次日验证：上一交易日的重点票候选今天怎么样
    res["picks_verify"] = verify(cfg, prev_day, res)
    res["summary"].update({"picks_avg": None, "picks_up": None, "picks_n": 0})
    if res["picks_verify"]:
        pv = [r["pct_today"] for r in res["picks_verify"] if isinstance(r.get("pct_today"), (int, float))]
        res["summary"]["picks_avg"] = round(statistics.mean(pv), 2) if pv else None
        res["summary"]["picks_up"] = sum(p > 0 for p in pv)
        res["summary"]["picks_n"] = len(pv)


def verify(cfg, prev_day: date, res: dict) -> list[dict]:
    p = Path(cfg.data_dir) / "fupan" / f"{prev_day.isoformat()}.json"
    if not p.exists():
        return []
    try:
        prev = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    today_pct = {r["code"]: r.get("pct") for r in res.get("top20", [])}
    zt = {r["code"] for r in res.get("ladder", [])}
    raw_p = Path(cfg.data_dir) / "fupan" / "raw" / f"{res['summary']['date']}.json"
    spot = {}
    if raw_p.exists():
        try:
            raw = json.loads(raw_p.read_text(encoding="utf-8"))
            spot = {s["code"]: s.get("pct") for s in raw.get("spot") or []}
            for y in raw.get("yzt") or []:
                spot.setdefault(str(y.get("c")), y.get("zdp"))
        except Exception:  # noqa: BLE001
            pass
    out = []
    for pk in prev.get("picks") or []:
        pct = spot.get(pk["code"], today_pct.get(pk["code"]))
        out.append({"type": pk.get("type"), "name": pk.get("name"), "code": pk.get("code"),
                    "pct_yday": pk.get("pct"), "pct_today": round(pct, 2) if isinstance(pct, (int, float)) else None,
                    "zt_today": pk.get("code") in zt})
    return out


# ============================== 回补历史 ==============================
def backfill(ctx, days: int = 60, only_missing: bool = False) -> dict:
    from . import fupan
    cfg = ctx.cfg
    ts = Tushare(cfg)
    if not ts.enabled():
        return {"error": "没有配置 tushare"}
    today = datetime.now(fupan_bj()).date()
    cal = ts.query("trade_cal", exchange="SSE", start_date=f"{today.year - 1}{today:%m%d}", end_date=today.strftime("%Y%m%d"),
                   is_open="1")
    opens = sorted({c["cal_date"] for c in cal if str(c.get("is_open")) == "1" and c["cal_date"] < today.strftime("%Y%m%d")})
    want = opens[-(days + 1):]  # 多取一天，用作第一天的"昨日涨停"
    hist_p = Path(cfg.data_dir) / "fupan" / "history.json"
    history = json.loads(hist_p.read_text(encoding="utf-8")) if hist_p.exists() else []
    live = {h["date"]: h for h in history if h.get("src") not in ("tushare",)}
    rows, prev_u, prev_rows = {}, None, []
    have = {h["date"] for h in history}
    for i_ds, ds in enumerate(want):
        iso0 = f"{ds[:4]}-{ds[4:6]}-{ds[6:]}"
        if only_missing and iso0 in have:
            prev_u = None
            continue
        if only_missing and prev_u is None and i_ds > 0:
            try:
                prev_u = ts.query("limit_list_d", trade_date=want[i_ds - 1], limit_type="U", retries=4)
            except Exception as e:  # noqa: BLE001
                log.warning("回补 %s 的前一天失败：%s", ds, e)
                continue
        try:
            u = ts.query("limit_list_d", trade_date=ds, limit_type="U", retries=4)
            z = ts.query("limit_list_d", trade_date=ds, limit_type="Z", retries=4)
            dn = ts.query("limit_list_d", trade_date=ds, limit_type="D", retries=4)
            daily = ts.query("daily", trade_date=ds, retries=4)
            kpl = ts.query("kpl_list", trade_date=ds, tag="涨停", retries=4)
        except Exception as e:  # noqa: BLE001
            log.warning("回补 %s 失败：%s", ds, e)
            prev_u = None
            continue
        dmap = {_c6(x["ts_code"]): x for x in daily}
        if prev_u is None:
            prev_u = u
            continue
        iso = f"{ds[:4]}-{ds[4:6]}-{ds[6:]}"
        is_st = lambda n: "ST" in (n or "").upper()  # noqa: E731
        zt_n, zt_real = len(u), len([x for x in u if not is_st(x.get("name"))])
        zb_rate = round(len(z) / (zt_n + len(z)) * 100, 1) if zt_n + len(z) else None
        ucodes = {_c6(x["ts_code"]) for x in u}
        ypcts = [dmap[_c6(x["ts_code"])]["pct_chg"] for x in prev_u if _c6(x["ts_code"]) in dmap]
        yzt_avg = round(statistics.mean(ypcts), 2) if ypcts else None
        promo = round(sum(_c6(x["ts_code"]) in ucodes for x in prev_u) / len(prev_u) * 100, 1) if prev_u else None
        max_b = max([int(x.get("limit_times") or 1) for x in u] or [0])
        dcodes = {_c6(x["ts_code"]) for x in dn if not is_st(x.get("name"))}
        damian = {_c6(x["ts_code"]) for x in prev_u if (dmap.get(_c6(x["ts_code"])) or {}).get("pct_chg", 0) <= -5}
        for c, x in dmap.items():
            if x.get("high") and x.get("pre_close") and (x["high"] - x["close"]) / x["pre_close"] * 100 >= 10:
                damian.add(c)
        loss = len(dcodes) + len(damian - dcodes)
        pcts = [x["pct_chg"] for x in daily if x.get("pct_chg") is not None]
        top20 = sorted(daily, key=lambda x: -(x.get("amount") or 0))[:20]
        th = Counter((x.get("lu_desc") or "").split("+")[0].strip() for x in kpl if x.get("lu_desc"))
        temp = fupan.temperature(zt_real, zb_rate, max_b, promo, loss)
        row = {"date": iso, "zt": zt_n, "zt_real": zt_real, "dt": len(dn), "zb_rate": zb_rate, "yzt_avg": yzt_avg,
               "max_boards": max_b, "promo": promo, "temp": temp["score"],
               "phase": fupan.phase(temp["score"], sorted([h for h in list(rows.values()) + history
                                                            if h["date"] < iso], key=lambda h: h["date"])[-5:]),
               "up": sum(p > 0 for p in pcts), "down": sum(p < 0 for p in pcts),
               "amount_yi": round(sum(x.get("amount") or 0 for x in daily) * 1000 / 1e8),
               "loss": loss, "top20_avg": round(statistics.mean([x["pct_chg"] for x in top20]), 2) if top20 else None,
               "median_pct": round(statistics.median(pcts), 2) if pcts else None,
               "fii_pct": (dmap.get(stock.code(cfg)) or {}).get("pct_chg"), "fii_price": (dmap.get(stock.code(cfg)) or {}).get("close"),
               "top_sectors": [{"sector": k, "count": v} for k, v in th.most_common(5)], "src": "tushare"}
        lv = live.get(iso)
        rows[iso] = {**row, **{k: v for k, v in lv.items() if v not in (None, 0, "", [])}, "src": "live"} if lv else row
        prev_rows.append(rows[iso])
        prev_u = u
    merged = {**{h["date"]: h for h in history}, **rows}
    out = sorted(merged.values(), key=lambda h: h["date"])[-250:]
    hist_p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    # latest.json 里的 history 也同步
    lp = Path(cfg.data_dir) / "fupan" / "latest.json"
    if lp.exists():
        j = json.loads(lp.read_text(encoding="utf-8"))
        j["history"] = out
        lp.write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")
    return {"days": len(rows), "calls": ts.calls, "first": min(rows) if rows else None, "last": max(rows) if rows else None}


def fupan_bj():
    from .timeutil import BJ
    return BJ
