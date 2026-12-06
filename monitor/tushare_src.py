"""tushare 数据（默认官方接口 api.tushare.pro；也可以在 [tushare] url 填你自己的地址）

商家要求：每分钟不超过 100 次请求；单次失败等 60 秒再重试；不适合盘中高频实时请求。
所以这里：两次请求之间至少隔 min_interval_seconds（至少 1.2 秒，约每分钟 50 次），
网络失败或被限流时等 60 秒重试（最多 2 次）；接口没权限之类的业务错误不重试。
配置在 config.toml 的 [tushare]：url、token。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

import requests

log = logging.getLogger("tushare")
_lock = threading.Lock()
_last = [0.0]


class TushareError(RuntimeError):
    pass


class Tushare:
    def __init__(self, cfg):
        t = cfg.section("tushare") or {}
        self.url = t.get("url", "") or "http://api.tushare.pro"
        self.token = t.get("token", "")
        self.gap = max(1.2, float(t.get("min_interval_seconds", 1.2)))
        self.s = requests.Session()
        self.calls = 0

    def enabled(self) -> bool:
        return bool(self.token)

    def _wait(self):
        with _lock:
            d = self.gap - (time.time() - _last[0])
            if d > 0:
                time.sleep(d)
            _last[0] = time.time()

    def query(self, api: str, fields: str = "", retries: int = 2, **params) -> list[dict]:
        body = {"api_name": api, "token": self.token, "params": params, "fields": fields}
        for attempt in range(retries + 1):
            self._wait()
            self.calls += 1
            try:
                r = self.s.post(self.url, json=body, timeout=30)
                r.raise_for_status()
                j = r.json()
            except Exception as e:  # noqa: BLE001  网络问题：等 60 秒重试
                if attempt < retries:
                    log.warning("tushare %s 请求失败，60 秒后重试：%s", api, str(e)[:120])
                    time.sleep(60)
                    continue
                raise TushareError(f"{api} 网络失败：{str(e)[:160]}") from None
            code, msg = j.get("code"), j.get("msg") or ""
            if code not in (0, "0", None):
                if (str(code) == "429" or any(k in msg for k in ("频", "过快", "limit", "每分钟", "too many"))) \
                        and attempt < retries:
                    log.warning("tushare %s 被限流，60 秒后重试：%s", api, msg[:120])
                    time.sleep(60)
                    continue
                raise TushareError(f"{api}：{msg[:160]}（code {code}）")
            data = j.get("data") or {}
            cols, items = data.get("fields") or [], data.get("items") or []
            return [dict(zip(cols, it)) for it in items]
        return []


# 对工作台可能有用的接口（参数都只取一天或很少的数据）
def probe_list(d: str, ts_code: str = "601138.SH") -> list[tuple[str, dict, str]]:
    return [
        ("trade_cal", {"exchange": "SSE", "start_date": "20261101", "end_date": "20261130"}, "交易日历"),
        ("limit_list_d", {"trade_date": d, "limit_type": "U"}, "涨停股明细（首封/末封时间、开板次数、连板统计）"),
        ("limit_list_d", {"trade_date": d, "limit_type": "D"}, "跌停股明细"),
        ("limit_list_d", {"trade_date": d, "limit_type": "Z"}, "炸板股明细"),
        ("limit_step", {"trade_date": d}, "连板天梯"),
        ("limit_cpt_list", {"trade_date": d}, "最强板块统计"),
        ("kpl_list", {"trade_date": d, "tag": "涨停"}, "开盘啦涨停榜（涨停原因、题材）"),
        ("kpl_concept", {"trade_date": d}, "开盘啦题材库"),
        ("ths_hot", {"trade_date": d, "market": "热股"}, "同花顺热榜"),
        ("dc_hot", {"trade_date": d, "market": "A股市场", "hot_type": "人气榜"}, "东方财富人气榜（历史）"),
        ("top_list", {"trade_date": d}, "龙虎榜每日明细"),
        ("top_inst", {"trade_date": d}, "龙虎榜机构/营业部明细"),
        ("hm_list", {}, "游资名录（知名游资对应营业部）"),
        ("hm_detail", {"trade_date": d}, "游资每日交易明细"),
        ("moneyflow_ind_ths", {"trade_date": d}, "同花顺行业资金流"),
        ("moneyflow_cnt_ths", {"trade_date": d}, "同花顺概念板块资金流"),
        ("moneyflow_mkt_dc", {"start_date": d, "end_date": d}, "东财大盘资金流"),
        ("ths_index", {"exchange": "A", "type": "N"}, "同花顺概念指数列表"),
        ("ths_daily", {"trade_date": d}, "同花顺板块指数行情"),
        ("daily", {"trade_date": d}, "全市场日线（可补历史成交额、涨跌家数）"),
        ("daily_basic", {"trade_date": d}, "每日指标（换手、市值）"),
        ("index_daily", {"ts_code": "000001.SH", "start_date": d, "end_date": d}, "指数日线"),
        ("stk_auction", {"trade_date": d}, "集合竞价"),
        ("moneyflow", {"trade_date": d, "ts_code": ts_code}, "个股资金流（关注个股）"),
        ("stk_factor_pro", {"trade_date": d, "ts_code": ts_code}, "技术因子（关注个股）"),
    ]


def probe(cfg, d: str = "20261127") -> Path:
    ts = Tushare(cfg)
    out = []
    from . import stock
    for api, params, label in probe_list(d, stock.ts_code(cfg)):
        t0 = time.time()
        row = {"api": api, "label": label, "params": params}
        try:
            rows = ts.query(api, retries=1, **params)
            row.update(ok=True, rows=len(rows), fields=list(rows[0].keys()) if rows else [],
                       sample=rows[:2])
        except Exception as e:  # noqa: BLE001
            row.update(ok=False, error=str(e)[:300])
        row["seconds"] = round(time.time() - t0, 1)
        out.append(row)
        log.info("tushare 探测 %s：%s", api, "可用 %s 行" % row.get("rows") if row.get("ok") else row.get("error"))
    p = Path(cfg.data_dir) / "fupan" / "_tushare_probe.json"
    p.write_text(json.dumps({"date": d, "calls": ts.calls, "results": out}, ensure_ascii=False, indent=1, default=str),
                 encoding="utf-8")
    return p
