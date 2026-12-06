"""资金面数据（东方财富公开接口，与 AKShare 背后的数据源相同，无需安装额外依赖）
- 主力资金：每日主力 / 超大单 / 大单 / 中单 / 小单净流入
- 融资融券：融资余额、融资买入、融资净买入、融券余额
- 龙虎榜：最近上榜记录
都只在写报告时调用，每天几次，不消耗 AI 额度。
"""
from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
      "Referer": "https://data.eastmoney.com/"}


def _secid(code: str) -> str:
    return ("1." if code[0] in "569" else "0.") + code


def _yi(x) -> float | None:
    try:
        return round(float(x) / 1e8, 2)
    except (TypeError, ValueError):
        return None


def fund_flow(code: str, days: int = 5) -> list[dict]:
    """最近几个交易日的资金流向（单位：亿元）"""
    r = requests.get(
        "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get",
        params={"lmt": days, "klt": 101, "secid": _secid(code), "fields1": "f1,f2,f3,f7",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65"},
        headers=UA, timeout=15,
    )
    r.raise_for_status()
    out = []
    for line in ((r.json() or {}).get("data") or {}).get("klines") or []:
        f = line.split(",")
        if len(f) < 13:
            continue
        out.append({
            "日期": f[0],
            "主力净流入(亿)": _yi(f[1]),
            "超大单(亿)": _yi(f[5]),
            "大单(亿)": _yi(f[4]),
            "中单(亿)": _yi(f[3]),
            "小单(亿)": _yi(f[2]),
            "主力净占比%": float(f[6]) if f[6] not in ("", "-") else None,
            "收盘价": float(f[11]) if f[11] not in ("", "-") else None,
            "涨跌幅%": float(f[12]) if f[12] not in ("", "-") else None,
        })
    return out


def _datacenter(report: str, columns: str, filt: str, sort: str, n: int) -> list[dict]:
    r = requests.get(
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
        params={"reportName": report, "columns": columns, "filter": filt, "sortColumns": sort,
                "sortTypes": -1, "pageSize": n, "pageNumber": 1, "source": "WEB", "client": "WEB"},
        headers=UA, timeout=15,
    )
    r.raise_for_status()
    return (((r.json() or {}).get("result") or {}).get("data")) or []


def margin(code: str, n: int = 5) -> list[dict]:
    """融资融券（单位：亿元）"""
    rows = _datacenter("RPTA_WEB_RZRQ_GGMX", "DATE,RZYE,RZMRE,RZCHE,RZJME,RQYE,RZRQYE",
                       f'(SCODE="{code}")', "DATE", n)
    return [{
        "日期": (x.get("DATE") or "")[:10],
        "融资余额(亿)": _yi(x.get("RZYE")),
        "融资买入(亿)": _yi(x.get("RZMRE")),
        "融资净买入(亿)": _yi(x.get("RZJME")),
        "融券余额(亿)": _yi(x.get("RQYE")),
    } for x in rows]


def billboard(code: str, n: int = 3) -> list[dict]:
    """最近的龙虎榜记录"""
    rows = _datacenter("RPT_DAILYBILLBOARD_DETAILSNEW",
                       "TRADE_DATE,EXPLANATION,CLOSE_PRICE,CHANGE_RATE,BILLBOARD_NET_AMT,BILLBOARD_BUY_AMT,BILLBOARD_SELL_AMT,EXPLAIN",
                       f'(SECURITY_CODE="{code}")', "TRADE_DATE", n)
    return [{
        "日期": (x.get("TRADE_DATE") or "")[:10],
        "上榜原因": x.get("EXPLANATION"),
        "涨跌幅%": round(x["CHANGE_RATE"], 2) if isinstance(x.get("CHANGE_RATE"), (int, float)) else None,
        "龙虎榜净买入(亿)": _yi(x.get("BILLBOARD_NET_AMT")),
        "买入(亿)": _yi(x.get("BILLBOARD_BUY_AMT")),
        "卖出(亿)": _yi(x.get("BILLBOARD_SELL_AMT")),
        "解读": x.get("EXPLAIN"),
    } for x in rows]


def snapshot(code: str, days: int = 5) -> dict:
    """报告用的资金面汇总；任何一项失败都不影响其他项"""
    out: dict = {}
    for name, fn in (("主力资金流向", lambda: fund_flow(code, days)),
                     ("融资融券", lambda: margin(code, days)),
                     ("龙虎榜（最近上榜）", lambda: billboard(code, 3))):
        try:
            out[name] = fn() or "无数据"
        except Exception as e:  # noqa: BLE001
            log.warning("资金面数据获取失败（%s）：%s", name, e)
            out[name] = "数据缺失"
    return out
