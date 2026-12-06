"""个股详情（工作台里点开某只股票时用）

- 基本情况：tushare stock_basic + stock_company（行业、地区、上市日期、主营业务），每周缓存一次到 fupan/basics.json
- 所属概念：东方财富个股所属板块（含今日涨跌幅），按需查询、当天缓存
- 涨停原因：开盘啦（最近一份复盘原始数据里的 kpl_list）
- 相关消息：本地数据库近 48 小时提到这只股票的飞书 / X / 雪球 / 科技新闻
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

from .timeutil import BJ, now_bj

log = logging.getLogger("stockinfo")
_cache: dict[str, tuple[float, dict]] = {}
_basics: dict = {}
_lock = threading.Lock()


def basics_path(cfg) -> Path:
    return Path(cfg.data_dir) / "fupan" / "basics.json"


def build_basics(cfg) -> dict:
    """从 tushare 拉全市场基本资料（约 4 次请求）"""
    from .tushare_src import Tushare
    ts = Tushare(cfg)
    out = {}
    for x in ts.query("stock_basic", "ts_code,name,industry,area,list_date,market", retries=3, list_status="L"):
        out[x["ts_code"][:6]] = {"name": x.get("name"), "industry": x.get("industry"), "area": x.get("area"),
                                 "list_date": x.get("list_date"), "market": x.get("market")}
    for ex in ("SSE", "SZSE", "BSE"):
        try:
            for x in ts.query("stock_company", "ts_code,main_business,city,province", retries=3, exchange=ex):
                c = x["ts_code"][:6]
                out.setdefault(c, {})
                out[c]["main"] = (x.get("main_business") or "")[:160]
                out[c]["city"] = x.get("city")
        except Exception as e:  # noqa: BLE001
            log.warning("stock_company %s 失败：%s", ex, e)
    basics_path(cfg).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    log.info("个股基本资料已更新：%d 只", len(out))
    return {"count": len(out)}


def ensure_basics(cfg, max_age_days: int = 7):
    p = basics_path(cfg)
    if not p.exists() or time.time() - p.stat().st_mtime > max_age_days * 86400:
        try:
            build_basics(cfg)
        except Exception as e:  # noqa: BLE001
            log.warning("个股基本资料更新失败：%s", e)


def _load_basics(cfg) -> dict:
    global _basics
    p = basics_path(cfg)
    if p.exists():
        m = p.stat().st_mtime
        if _basics.get("_m") != m:
            try:
                _basics = json.loads(p.read_text(encoding="utf-8"))
                _basics["_m"] = m
            except Exception:  # noqa: BLE001
                pass
    return _basics


def _secid(code: str) -> str:
    return ("1." if code[0] in "569" else "0.") + code


def concepts(code: str) -> list[dict]:
    """东方财富：个股所属板块（行业 / 概念 / 地域）及今日涨跌幅"""
    try:
        r = requests.get("https://push2.eastmoney.com/api/qt/slist/get",
                         params={"spt": 3, "pi": 0, "pz": 60, "po": 1, "fid": "f3", "fltt": 2, "invt": 2,
                                 "ut": "fa5fd1943c7b386f172d6893dbfba10b", "secid": _secid(code),
                                 "fields": "f12,f14,f3"},
                         headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}, timeout=8)
        diff = ((r.json() or {}).get("data") or {}).get("diff") or []
        if isinstance(diff, dict):
            diff = list(diff.values())
        from .fupan import _junk_concept, _num
        return [{"name": x.get("f14"), "pct": _num(x.get("f3"))} for x in diff
                if x.get("f14") and not _junk_concept(x.get("f14"))][:30]
    except Exception as e:  # noqa: BLE001
        log.warning("所属概念查询失败 %s：%s", code, e)
        return []


def kpl_reason(cfg, code: str) -> dict:
    """最近一份复盘原始数据里的开盘啦涨停原因"""
    raws = sorted((Path(cfg.data_dir) / "fupan" / "raw").glob("????-??-??.json"))[-3:]
    for p in reversed(raws):
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for x in (raw.get("ts") or {}).get("kpl") or []:
            if str(x.get("ts_code", ""))[:6] == code:
                return {"date": p.stem, "reason": x.get("lu_desc") or "", "theme": x.get("theme") or "",
                        "status": x.get("status") or "", "time": x.get("lu_time") or ""}
    return {}


def news(db, name: str, code: str) -> list[dict]:
    if not name:
        return []
    try:
        rows = db.q("SELECT ts, source, channel, level, text FROM items WHERE ts>? AND (text LIKE ? OR text LIKE ?) "
                    "ORDER BY ts DESC LIMIT 8", (int(time.time()) - 48 * 3600, f"%{name}%", f"%{code}%"))
        from .fupan import SRC_NAME
        return [{"time": datetime.fromtimestamp(r["ts"], BJ).strftime("%m-%d %H:%M"),
                 "source": SRC_NAME.get(r["source"], r["source"]), "channel": r["channel"] or "",
                 "level": {"red": "🔴", "yellow": "🟡", "blue": "🔵"}.get(r["level"] or "", ""),
                 "text": (r["text"] or "")[:160].replace("\n", " ")} for r in rows]
    except Exception:  # noqa: BLE001
        return []


def hot_concepts(cfg) -> set[str]:
    p = Path(cfg.data_dir) / "live" / "latest.json"
    names = set()
    try:
        j = json.loads(p.read_text(encoding="utf-8"))
        if j.get("date") == now_bj().date().isoformat():
            names |= {c["name"] for c in j.get("concept_top", [])[:15]}
            names |= {s["sector"] for s in j.get("sectors", [])[:10]}
    except Exception:  # noqa: BLE001
        pass
    return names


def get(cfg, db, code: str) -> dict:
    key = f"{code}:{now_bj():%Y%m%d%H}"
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    b = _load_basics(cfg).get(code, {})
    cons = concepts(code)
    hot = hot_concepts(cfg)
    for c in cons:
        c["hot"] = c["name"] in hot or (c["pct"] is not None and c["pct"] >= 3)
    kr = kpl_reason(cfg, code)
    out = {"code": code, "name": b.get("name", ""), "industry": b.get("industry", ""), "area": b.get("area", ""),
           "city": b.get("city", ""), "list_date": b.get("list_date", ""), "main": b.get("main", ""),
           "concepts": cons, "maybe": [c["name"] for c in cons if c["hot"]][:5], "kpl": kr,
           "news": news(db, b.get("name", ""), code),
           "url": f"https://quote.eastmoney.com/{'sh' if code[0] in '569' else 'bj' if code[0] in '48' else 'sz'}{code}.html"}
    with _lock:
        _cache[key] = (time.time(), out)
        if len(_cache) > 500:
            for k in list(_cache)[:200]:
                _cache.pop(k, None)
    return out
