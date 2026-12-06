"""用真浏览器读雪球。

雪球的防火墙会先返回一段 JavaScript 验证页（页面里有 renderData / _waf_），只有真浏览器执行完才放行，
所以普通的 requests 就算带上登录 Cookie 也过不去。这里提供两种浏览器读取方式：

1. 本机 Google Chrome 的无头模式：不用安装任何东西（默认）。
2. Playwright（可选，装了就优先用，更稳）：.venv/bin/pip install playwright
   默认驱动本机已安装的 Google Chrome，不需要另外下载浏览器。

两种方式共用一个独立的浏览器资料目录（默认 数据文件夹/xueqiu_browser），和你平时用的 Chrome
完全分开。第一次访问会自动拿到游客凭证；如果雪球要求登录，运行「雪球浏览器登录.command」，
在弹出的窗口里登录一次即可，之后自动复用。
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path

HOME = "https://xueqiu.com/"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
)
CHROME_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)


class WafBlocked(RuntimeError):
    """雪球防火墙验证没有通过"""


def find_chrome(configured: str = "") -> str | None:
    for p in ((configured,) if configured else ()) + CHROME_PATHS:
        if p and Path(p).expanduser().exists():
            return str(Path(p).expanduser())
    return shutil.which("google-chrome") or shutil.which("chromium")


def is_waf(text: str) -> bool:
    return "renderData" in (text or "") and "_waf_" in (text or "")


def json_from_page(page: str) -> dict:
    """浏览器打开 JSON 地址后，页面是 <pre>JSON</pre>；从中取出数据"""
    if is_waf(page):
        raise WafBlocked("雪球防火墙验证没有通过")
    m = re.search(r"<pre[^>]*>(.*?)</pre>", page or "", re.S)
    text = m.group(1) if m else re.sub(r"<[^>]+>", " ", page or "")
    text = html.unescape(text).strip()
    a, b = text.find("{"), text.rfind("}")
    if a == -1 or b <= a:
        raise ValueError(f"页面里没有数据：{text[:80]!r}")
    return json.loads(text[a:b + 1])


class ChromeHeadless:
    """调用本机 Chrome 的无头模式打开地址，取 JavaScript 执行完之后的页面"""

    name = "Chrome 无头模式"

    def __init__(self, chrome: str, profile: Path, wait_ms: int = 12000, timeout: int = 60):
        self.chrome, self.profile, self.wait_ms, self.timeout = chrome, profile, wait_ms, timeout

    def dump(self, url: str) -> str:
        self.profile.mkdir(parents=True, exist_ok=True)
        args = [
            self.chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--disable-background-networking", "--mute-audio", "--lang=zh-CN",
            f"--user-data-dir={self.profile}", f"--user-agent={UA}",
            # 给页面里的验证脚本留出执行和自动刷新的时间，再输出页面
            f"--virtual-time-budget={self.wait_ms}", "--dump-dom", url,
        ]
        p = subprocess.run(args, capture_output=True, text=True, timeout=self.timeout)
        if not (p.stdout or "").strip():
            raise RuntimeError(f"Chrome 没有输出（退出码 {p.returncode}）：{(p.stderr or '').strip()[-160:]}")
        return p.stdout

    def get_json_many(self, urls: list[str]) -> list[dict]:
        out = []
        for url in urls:
            try:
                out.append(json_from_page(self.dump(url)))
            except (WafBlocked, ValueError):
                # 先打开首页：拿游客凭证、通过防火墙验证（存在浏览器资料目录里，之后复用），再试一次
                self.dump(HOME)
                out.append(json_from_page(self.dump(url)))
        return out


class PlaywrightBrowser:
    """用 Playwright 驱动浏览器（可选）。一次打开浏览器，连续读几个地址"""

    name = "Playwright"

    def __init__(self, profile: Path):
        self.profile = profile

    def get_json_many(self, urls: list[str]) -> list[dict]:
        from playwright.sync_api import sync_playwright  # .venv/bin/pip install playwright

        self.profile.mkdir(parents=True, exist_ok=True)
        kw = dict(headless=True, user_agent=UA, locale="zh-CN",
                  args=["--disable-blink-features=AutomationControlled"])
        with sync_playwright() as p:
            try:
                ctx = p.chromium.launch_persistent_context(str(self.profile), channel="chrome", **kw)
            except Exception:  # noqa: BLE001  没装 Google Chrome 时用 Playwright 自带的浏览器
                ctx = p.chromium.launch_persistent_context(str(self.profile), **kw)
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(HOME, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(3000)
                return [self._one(page, u) for u in urls]
            finally:
                ctx.close()

    @staticmethod
    def _one(page, url: str) -> dict:
        last: Exception | None = None
        for i in range(3):
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1500 * (i + 1))
            try:
                return json_from_page(page.content())
            except (WafBlocked, ValueError) as e:
                last = e
        raise last or WafBlocked("雪球防火墙验证没有通过")
