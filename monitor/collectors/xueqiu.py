"""雪球：关注个股的讨论（最新 + 热门）

雪球有防火墙：普通请求会拿到一段 JavaScript 验证页。读取方式按顺序尝试：
requests（快，偶尔能过）→ Playwright（装了才用）→ 本机 Chrome 无头模式（不用装东西）。
requests 被拦过以后，6 小时内直接用浏览器。详见 xueqiu_browser.py。
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from urllib.parse import urlencode

import requests

from ..timeutil import parse_time, ts
from .base import Collector
from .xueqiu_browser import ChromeHeadless, PlaywrightBrowser, WafBlocked, find_chrome, is_waf
from .. import stock

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
API = "https://xueqiu.com/query/v1/symbol/search/status.json"
LOGIN_HINT = "可能需要登录：在 Mac 上运行「雪球浏览器登录.command」登录一次"


def strip_html(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s or "")
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s).strip()


def check(data) -> dict:
    """雪球返回了错误（比如要求登录）时抛出，带上原因"""
    if not isinstance(data, dict) or "list" not in data:
        desc = data.get("error_description") if isinstance(data, dict) else ""
        code = data.get("error_code") if isinstance(data, dict) else ""
        raise RuntimeError(f"雪球返回错误 {code}：{desc or str(data)[:80]}（{LOGIN_HINT}）")
    return data


class XueqiuCollector(Collector):
    name = "xueqiu"

    def enabled(self) -> bool:
        return bool(self.ctx.cfg.get("xueqiu", "enabled", True))

    @staticmethod
    def params(sym: str, sort: str, count: int = 20) -> dict:
        return {"count": count, "comment": 0, "symbol": sym, "hl": 0, "source": "all",
                "sort": sort, "page": 1, "q": "", "type": 11}

    def profile(self) -> Path:
        p = self.ctx.cfg.get("xueqiu", "browser_profile", "")
        return Path(p).expanduser() if p else self.ctx.cfg.data_dir / "xueqiu_browser"

    def chrome(self) -> str | None:
        return find_chrome(self.ctx.cfg.get("xueqiu", "chrome_path", ""))

    # ---------- 三种读取方式：参数列表 → JSON 列表 ----------
    def fetchers(self, force_all: bool = False) -> list:
        mode = "auto" if force_all else self.ctx.cfg.get("xueqiu", "mode", "auto")  # auto / browser / requests
        out = []
        if mode in ("auto", "requests"):
            out.append(("requests", self._via_requests))
        if mode in ("auto", "browser"):
            try:
                import playwright  # noqa: F401
                out.append(("Playwright", self._via_playwright))
            except ImportError:
                pass
            if self.chrome():
                out.append(("Chrome 无头模式", self._via_chrome))
        return out

    def _session(self) -> requests.Session:
        """把配置里的 Cookie 放进会话，再访问一次首页，让雪球补发 xq_a_token 等登录凭证"""
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Referer": f"https://xueqiu.com/S/{stock.xq_symbol(self.ctx.cfg)}",
                          "Accept": "application/json, text/plain, */*",
                          "Accept-Language": "zh-CN,zh;q=0.9"})
        cookie = self.ctx.cfg.get("xueqiu", "cookie", "")
        for kv in cookie.split(";"):
            if "=" in kv:
                k, v = kv.split("=", 1)
                s.cookies.set(k.strip(), v.strip(), domain=".xueqiu.com")
        if not cookie and self.ctx.cfg.get("xueqiu", "use_browser_cookie", True):
            try:
                import browser_cookie3  # pip install browser_cookie3
                s.cookies.update(browser_cookie3.chrome(domain_name="xueqiu.com"))
            except Exception:  # noqa: BLE001
                pass
        if "xq_a_token" not in s.cookies:
            try:
                s.get("https://xueqiu.com/", headers={"Accept": "text/html"}, timeout=20)
            except requests.RequestException:
                pass
        return s

    def _via_requests(self, plist: list[dict]) -> list[dict]:
        s = self._session()
        out = []
        for params in plist:
            r = s.get(API, params=params, timeout=20)
            if is_waf(r.text):
                raise WafBlocked("普通请求被雪球防火墙拦截")
            if r.status_code in (400, 401, 403):
                raise RuntimeError(f"雪球拒绝访问（HTTP {r.status_code}）（{LOGIN_HINT}）")
            r.raise_for_status()
            try:
                out.append(r.json())
            except ValueError:
                raise RuntimeError(f"雪球返回的不是数据：{r.text[:80]!r}") from None
        return out

    def _via_chrome(self, plist: list[dict]) -> list[dict]:
        c = ChromeHeadless(self.chrome(), self.profile())
        return c.get_json_many([f"{API}?{urlencode(p)}" for p in plist])

    def _via_playwright(self, plist: list[dict]) -> list[dict]:
        return PlaywrightBrowser(self.profile()).get_json_many([f"{API}?{urlencode(p)}" for p in plist])

    def fetch(self, plist: list[dict]) -> list[dict]:
        errors = []
        skip_requests_until = self.ctx.db.get_state("xueqiu_waf_until") or 0
        for name, fn in self.fetchers():
            if name == "requests" and ts() < skip_requests_until:
                continue
            try:
                return [check(d) for d in fn(plist)]
            except WafBlocked as e:
                if name == "requests":
                    self.ctx.db.set_state("xueqiu_waf_until", ts() + 6 * 3600)
                errors.append(f"{name}：{e}")
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}：{str(e)[:160]}")
        if not errors:
            raise RuntimeError("雪球：没有可用的读取方式（没找到 Google Chrome，也没装 Playwright）")
        raise RuntimeError("雪球读取失败｜" + "｜".join(errors))

    # ---------- 采集 ----------
    def run(self) -> int:
        sym = stock.xq_symbol(self.ctx.cfg)
        new = 0
        for data in self.fetch([self.params(sym, "time"), self.params(sym, "reply")]):
            for p in data.get("list", []):
                pid = str(p.get("id"))
                text = strip_html(p.get("text") or p.get("description") or "")
                title = strip_html(p.get("title") or "")
                if title:
                    text = f"{title}\n{text}"
                if not text:
                    continue
                user = p.get("user") or {}
                item = {
                    "source": "xueqiu",
                    "source_id": pid,
                    "channel": "雪球",
                    "author": user.get("screen_name", ""),
                    "ts": parse_time(p.get("created_at")),
                    "text": text[:3000],
                    "url": f"https://xueqiu.com/{user.get('id', '')}/{pid}",
                    "meta": {
                        "reply": p.get("reply_count", 0),
                        "like": p.get("like_count", 0),
                        "retweet": p.get("retweet_count", 0),
                        "followers": user.get("followers_count", 0),
                        "verified": bool(user.get("verified")),
                    },
                }
                if self.save(item):
                    new += 1
                else:
                    # 已存在：更新互动数，供雪球整理排序
                    self.ctx.db.x("UPDATE items SET meta=? WHERE source='xueqiu' AND source_id=?",
                                  (json.dumps(item["meta"]), pid))
        return new
