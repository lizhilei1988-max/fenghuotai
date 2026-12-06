"""公司公告（巨潮资讯）与上证 e 互动"""
from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, time, timedelta

import requests

from ..timeutil import BJ, now_bj, parse_time
from .base import Collector
from .. import stock

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"


def fresh_cutoff(cal) -> int:
    """新消息的起点：上一个交易日 0 点（北京时间）。早于它发布的公告、e 互动只存档，
    不当新消息判断和推送（第一次运行时接口会把最近几十条旧公告一起返回）"""
    prev = cal.prev_trading_day(now_bj().date())
    return int(datetime.combine(prev, time(0, 0), BJ).timestamp())


class AnnouncementCollector(Collector):
    name = "announcement"

    def enabled(self) -> bool:
        return bool(self.ctx.cfg.get("announcements", "enabled", True))

    def run(self) -> int:
        """先试巨潮；巨潮拒绝访问（海外网络常见）时改用东方财富公告接口"""
        try:
            return self._cninfo()
        except Exception as e:  # noqa: BLE001
            self.log.info("巨潮公告不可用（%s），改用东方财富", str(e)[:60])
            return self._eastmoney()

    def _save(self, sid: str, title: str, t, url: str, author: str = "") -> bool:
        ts_ = parse_time(t)
        item = {
            "source": "announcement",
            "source_id": sid,
            "channel": "公司公告",
            "author": author,
            "ts": ts_,
            "text": f"【公告】{title}",
            "url": url,
            "meta": {"credibility": "A"},
            "priority": 1,
        }
        if ts_ is None or ts_ < fresh_cutoff(self.ctx.cal):
            item["stage"] = "skipped"  # 旧公告或发布时间不明：只存档
            if ts_ is None:
                self.log.warning("公告发布时间无法解析，只存档不推送：%s（%r）", title[:40], t)
        return bool(self.save(item))

    def _cninfo(self) -> int:
        code = stock.code(self.ctx.cfg)
        end = now_bj().date()
        start = end - timedelta(days=3)
        r = requests.post(
            "http://www.cninfo.com.cn/new/hisAnnouncement/query",
            data={
                "stock": f"{code},gssh0{code}",
                "tabName": "fulltext", "pageSize": 30, "pageNum": 1,
                "column": "sse", "category": "", "plate": "sh", "seDate": f"{start}~{end}",
                "searchkey": "", "secid": "", "sortName": "", "sortType": "", "isHLtitle": "true",
            },
            headers={
                "User-Agent": UA, "X-Requested-With": "XMLHttpRequest",
                "Origin": "http://www.cninfo.com.cn",
                "Referer": f"http://www.cninfo.com.cn/new/disclosure/stock?stockCode={code}&orgId=gssh0{code}",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            },
            timeout=20,
        )
        r.raise_for_status()
        new = 0
        for a in (r.json() or {}).get("announcements") or []:
            title = re.sub(r"<[^>]+>", "", a.get("announcementTitle", ""))
            url = "http://static.cninfo.com.cn/" + a["adjunctUrl"] if a.get("adjunctUrl") else ""
            # 统一用标题+日期做去重键，避免两个接口重复收录同一份公告
            if self._save(_key(title, a.get("announcementTime")), title, a.get("announcementTime"), url,
                          a.get("secName", "")):
                new += 1
        return new

    def _eastmoney(self) -> int:
        code = stock.code(self.ctx.cfg)
        r = requests.get(
            "https://np-anotice-stock.eastmoney.com/api/security/ann",
            params={"sr": -1, "page_size": 30, "page_index": 1, "ann_type": "A",
                    "client_source": "web", "stock_list": code},
            headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/"},
            timeout=20,
        )
        r.raise_for_status()
        new = 0
        for a in ((r.json() or {}).get("data") or {}).get("list") or []:
            title = a.get("title") or a.get("title_ch") or ""
            # display_time 形如 "2026-10-30 21:42:19:713"；解析不了时退回 notice_date
            t = next((v for v in (a.get("display_time"), a.get("notice_date")) if parse_time(v)), None)
            url = f"https://data.eastmoney.com/notices/detail/{code}/{a.get('art_code', '')}.html"
            if title and self._save(_key(title, t), title, t, url):
                new += 1
        return new


def _key(title: str, t) -> str:
    """公告去重键：标题 + 发布日期"""
    from ..timeutil import fmt
    ts_ = parse_time(t)
    day = fmt(ts_, "%Y%m%d") if ts_ else ""
    clean = re.sub(r"\s", "", title)
    return hashlib.md5(f"{clean}|{day}".encode()).hexdigest()[:20]


class SseQaCollector(Collector):
    """上证 e 互动：投资者提问与董秘回复
    官方没有公开接口，这里依次尝试几种网页接口，哪种能用就记住哪种；都不行时降低频率，不反复报警"""

    name = "sse_qa"
    BASE = "https://sns.sseinfo.com"

    def enabled(self) -> bool:
        return bool(self.ctx.cfg.get("announcements", "sse_interaction", True))

    def _get(self, method, path, **kw):
        h = {"User-Agent": UA, "Referer": self.BASE + "/", "X-Requested-With": "XMLHttpRequest"}
        r = requests.request(method, self.BASE + path, headers=h, timeout=20, **kw)
        r.raise_for_status()
        return r.text

    def _uid(self, code: str) -> str | None:
        uid = self.ctx.db.get_state("sse_qa_uid")
        if uid:
            return uid
        for path in (f"/ajax/getCompany.do?data={code}", f"/ajax/searchCompany.do?keyword={code}"):
            try:
                t = self._get("GET", path)
            except Exception:  # noqa: BLE001
                continue
            m = re.search(r'"?uid"?\s*[:=]\s*"?(\d+)', t) or re.search(r"uid=(\d+)", t)
            if m:
                self.ctx.db.set_state("sse_qa_uid", m.group(1))
                return m.group(1)
        return None

    def _pages(self, code: str):
        """依次尝试的接口；成功的那个会被记住"""
        tries = []
        uid = self._uid(code)
        if uid:
            tries.append(("uid", lambda: self._get("POST", "/ajax/userfeeds.do", data={
                "typeCode": "company", "type": "11", "pageSize": "20", "uid": uid, "page": "1"})))
        tries.append(("feeds", lambda: self._get("GET", "/ajax/feeds.do", params={
            "type": "11", "pageSize": "20", "lastid": "-1", "show": "1", "page": "1", "keyword": code})))
        tries.append(("search", lambda: self._get("GET", "/qasearch.do", params={"keyword": code})))
        best = self.ctx.db.get_state("sse_qa_mode")
        tries.sort(key=lambda t: 0 if t[0] == best else 1)
        errs = []
        for mode, fn in tries:
            try:
                page = fn()
            except Exception as e:  # noqa: BLE001
                errs.append(f"{mode}:{str(e)[:40]}")
                continue
            if "m_feed_item" in page or "m_feed_txt" in page:
                if mode != best:
                    self.ctx.db.set_state("sse_qa_mode", mode)
                    self.log.info("e互动接口可用：%s", mode)
                return page
            errs.append(f"{mode}:无数据")
        raise RuntimeError("e互动接口都不可用（" + "；".join(errs) + "）")

    def run(self) -> int:
        code = stock.code(self.ctx.cfg)
        # 连续失败时降频：最多每 6 小时试一次，避免刷报错
        fails = self.ctx.db.get_state("sse_qa_fails") or 0
        last = self.ctx.db.get_state("sse_qa_last_try") or 0
        from ..timeutil import ts as _ts
        if fails >= 3 and _ts() - last < 6 * 3600:
            return 0
        self.ctx.db.set_state("sse_qa_last_try", _ts())
        try:
            page = self._pages(code)
        except Exception:
            self.ctx.db.set_state("sse_qa_fails", fails + 1)
            raise
        self.ctx.db.set_state("sse_qa_fails", 0)
        blocks = re.split(r'<div class="m_feed_item"', page)[1:] or [page]
        new = 0
        for b in blocks:
            if code not in b and stock.name(self.ctx.cfg) not in b:
                continue
            fid = re.search(r'id="item-(\d+)"', b) or re.search(r'data-id="(\d+)"', b)
            texts = [
                html.unescape(re.sub(r"<[^>]+>", "", t)).strip()
                for t in re.findall(r'<div class="m_feed_txt"[^>]*>(.*?)</div>', b, re.S)
            ]
            texts = [t for t in texts if t]
            if len(texts) < 2:
                continue  # 只关心已回复的
            q, a = texts[0], texts[1]
            tm = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2})", b)
            sid = fid.group(1) if fid else hashlib.md5(q.encode()).hexdigest()[:16]
            t = parse_time(tm.group(1)) if tm else None
            item = {
                "source": "sse_qa",
                "source_id": sid,
                "channel": "上证e互动",
                "author": "董秘回复",
                "ts": t,
                "text": f"【e互动】问：{q}\n答：{a}",
                "url": self.BASE + "/",
                "meta": {"credibility": "A"},
                "priority": 1,
            }
            if t is not None and t < fresh_cutoff(self.ctx.cal):
                item["stage"] = "skipped"  # 旧问答只存档
            if self.save(item):
                new += 1
        return new
