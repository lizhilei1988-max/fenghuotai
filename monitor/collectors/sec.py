"""SEC EDGAR：监控关注个股的美国大客户和同业的官方公告（8-K 重大事项、10-Q 季报、10-K 年报）
数据来自美国证监会公开接口（免费，无需 key；按 SEC 要求带联系方式的 User-Agent，频率远低于每秒 10 次的上限）
"""
from __future__ import annotations

import html
import re
import time

import requests

from ..timeutil import parse_time, ts
from .base import Collector

# 默认示例（工业富联）监控的公司：名称 → CIK（美国证监会编号）。盯别的股票时在 [sec] companies 里填自己的
DEFAULT_COMPANIES = {
    "英伟达": 1045810, "戴尔": 1571996, "超微电脑": 1375365, "慧与HPE": 1645590, "甲骨文": 1341439,
    "微软": 789019, "Meta": 1326801, "亚马逊": 1018724, "谷歌": 1652044,
}
CORE = {"英伟达", "戴尔", "超微电脑", "慧与HPE"}  # 默认示例（工业富联）里和业务最直接相关的几家，优先
FORMS = {"8-K": "重大事项公告", "10-Q": "季度报告", "10-K": "年度报告", "8-K/A": "重大事项公告（更正）"}
ITEMS = {
    "1.01": "签订重大协议", "1.02": "终止重大协议", "2.01": "完成收购或出售资产", "2.02": "发布业绩",
    "2.05": "重组或裁员", "2.06": "资产减值", "3.01": "退市或上市规则问题", "5.02": "高管或董事变动",
    "5.07": "股东大会投票结果", "7.01": "公开披露（Reg FD）", "8.01": "其他重大事项", "9.01": "财务报表及附件",
}


class SecCollector(Collector):
    name = "sec"

    def enabled(self) -> bool:
        return bool(self.ctx.cfg.get("sec", "enabled", False))

    def _headers(self) -> dict:
        ua = self.ctx.cfg.get("sec", "user_agent", "")
        if not ua:  # SEC 要求请求里带真实的联系方式
            raise RuntimeError("请在 config.toml 的 [sec] user_agent 填上你的名字和邮箱，例如 \"fenghuotai yourname@example.com\"")
        return {"User-Agent": ua, "Accept-Encoding": "gzip, deflate"}

    def _get(self, url: str, as_json: bool = True):
        r = requests.get(url, headers=self._headers(), timeout=20)
        r.raise_for_status()
        time.sleep(0.2)  # 远低于 SEC 每秒 10 次的上限
        return r.json() if as_json else r.text

    def _excerpt(self, cik: int, acc: str, primary: str, items: str) -> str:
        """8-K 业绩公告的正文通常在附件 99.1（新闻稿）里，取开头一段作为摘录"""
        base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
        target = primary
        try:
            idx = self._get(base + "index.json")
            names = [i["name"] for i in idx.get("directory", {}).get("item", [])]
            ex = next((n for n in names if re.search(r"(ex|exhibit)[-_]?99", n, re.I) and n.lower().endswith((".htm", ".html"))), None)
            if ex:
                target = ex
        except Exception:  # noqa: BLE001
            pass
        try:
            raw = self._get(base + target, as_json=False)
        except Exception:  # noqa: BLE001
            return ""
        raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
        txt = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        txt = re.sub(r"\s+", " ", txt).strip()
        return txt[:2500]

    def run(self) -> int:
        from .. import stock
        companies = self.ctx.cfg.get("sec", "companies", None) or (
            DEFAULT_COMPANIES if stock.code(self.ctx.cfg) == stock.DEFAULT_CODE else {})
        if not companies:
            return 0
        new = 0
        errors = []
        for name, cik in companies.items():
            try:
                new += self._company(name, int(cik))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}: {str(e)[:60]}")
        if errors and len(errors) == len(companies):
            raise RuntimeError("; ".join(errors)[:300])
        return new

    def _company(self, name: str, cik: int) -> int:
        d = self._get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        rc = d.get("filings", {}).get("recent", {})
        key = f"sec_seen:{cik}"
        seen = set(self.ctx.db.get_state(key) or [])
        first_run = not seen
        new = 0
        for i, form in enumerate(rc.get("form", [])[:40]):
            acc = rc["accessionNumber"][i]
            if acc in seen:
                continue
            seen.add(acc)
            if form not in FORMS:
                continue
            t = parse_time(rc.get("acceptanceDateTime", [None] * 40)[i]) or parse_time(rc["filingDate"][i])
            if first_run and t and ts() - t > 3 * 86400:
                continue  # 第一次运行只收最近 3 天的，不翻旧账
            items = rc.get("items", [""] * 40)[i] or ""
            item_desc = "、".join(ITEMS.get(x.strip(), x.strip()) for x in items.split(",") if x.strip() and x.strip() != "9.01")
            excerpt = self._excerpt(cik, acc, rc["primaryDocument"][i], items) if form.startswith("8-K") else ""
            text = (f"【SEC 公告】{name}（{d.get('name', '')}）提交 {form} {FORMS[form]}"
                    + (f"：{item_desc}" if item_desc else "")
                    + (f"\n{excerpt}" if excerpt else ""))
            item = {
                "source": "sec",
                "source_id": acc,
                "channel": "SEC公告",
                "author": name,
                "ts": t or ts(),
                "text": text,
                "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{rc['primaryDocument'][i]}",
                "meta": {"credibility": "A", "form": form, "items": items},
                "priority": 1 if (name in (self.ctx.cfg.get("sec", "core", None) or CORE) or "2.02" in items or "1.01" in items) else 0,
            }
            if self.save(item):
                new += 1
        self.ctx.db.set_state(key, sorted(seen)[-300:])
        return new
