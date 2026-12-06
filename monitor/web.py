"""本机复盘工作台：只在这台 Mac 上（127.0.0.1）提供网页，独立运行。

- http://127.0.0.1:8848/           工作台页面（monitor/web/index.html）
- /api/latest、/api/day?date=、/api/dates   三图复盘数据（fupan 目录）
- /api/notes  GET 读取 / POST 保存你的复盘笔记（fupan/notes.json）
- make_app()  生成可双击打开的「三图复盘工作台.app」（独立窗口），放到 ~/Applications 和桌面
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

log = logging.getLogger("web")
ROOT = Path(__file__).resolve().parent / "web"
APP_NAME = "三图复盘工作台"

# 页面打开状态：页面开着时会定时请求（工作台每 30 秒 /api/ping，看盘台每 15–30 秒取数），
# 超过 OPEN_WINDOW 秒没请求就当作已关闭。三图复盘的 AI 结论、实时看盘台的取数都只在打开时运行，省额度。
OPEN_WINDOW = 150
SEEN = {"fupan": 0.0, "live": 0.0}
BUSY = {"fupan": False}
_FUPAN_PATHS = {"/", "/index.html", "/api/latest", "/api/day", "/api/dates", "/api/notes"}
_LIVE_PATHS = {"/live", "/live.html", "/api/live", "/api/fii"}


def viewing(kind: str, within: float = OPEN_WINDOW) -> bool:
    return time.time() - SEEN.get(kind, 0.0) < within


def serve(cfg, port: int = 8848, db=None):
    db_ref = [db] if db is not None else []
    data = Path(cfg.data_dir) / "fupan"
    data.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # 不写访问日志
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _file(self, p: Path, ctype: str):
            if p.is_file():
                body = p.read_bytes()
                if ctype.startswith("text/html"):  # 页面里的 {{STOCK}} {{CODE}} 换成你关注的股票
                    from . import stock
                    body = (body.decode("utf-8").replace("{{STOCK}}", stock.name(cfg))
                            .replace("{{CODE}}", stock.code(cfg)).encode("utf-8"))
                self._send(200, body, ctype)
            else:
                self._json({"error": "还没有数据"}, 404)

        def _local(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def do_GET(self):
            if not self._local():
                return self._json({"error": "forbidden"}, 403)
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path in _FUPAN_PATHS:
                SEEN["fupan"] = time.time()
            elif u.path in _LIVE_PATHS:
                SEEN["live"] = time.time()
            if u.path == "/api/ping":
                page = (q.get("page") or [""])[0]
                if page in SEEN:
                    SEEN[page] = time.time()
                lp = data / "latest.json"
                return self._json({"ok": True, "ver": lp.stat().st_mtime if lp.exists() else 0,
                                   "busy": bool(BUSY.get(page))})
            if u.path in ("/", "/index.html"):
                return self._file(ROOT / "index.html", "text/html; charset=utf-8")
            if u.path in ("/ai", "/ai.html"):
                return self._file(ROOT / "ai.html", "text/html; charset=utf-8")
            if u.path == "/icon-ai.png":
                return self._file(ROOT / "icon-ai.png", "image/png")
            if u.path == "/api/ai":
                from . import aiswitch
                if not db_ref:
                    return self._json({"error": "数据库不可用"}, 500)
                from .llm import Kimi
                return self._json(aiswitch.status(cfg, db_ref[0], Kimi(cfg, db_ref[0])))
            if u.path in ("/live", "/live.html"):
                return self._file(ROOT / "live.html", "text/html; charset=utf-8")
            if u.path == "/drill.js":
                return self._file(ROOT / "drill.js", "application/javascript; charset=utf-8")
            if u.path == "/api/fii":
                return self._file(Path(cfg.data_dir) / "live" / "fii.json", "application/json; charset=utf-8")
            if u.path == "/api/stock":
                code = (q.get("code") or [""])[0]
                if not re.fullmatch(r"\d{6}", code):
                    return self._json({"error": "代码不对"}, 400)
                from . import stockinfo
                return self._json(stockinfo.get(cfg, db_ref[0], code) if db_ref else {"error": "数据库不可用"})
            if u.path == "/api/live":
                return self._file(Path(cfg.data_dir) / "live" / "latest.json", "application/json; charset=utf-8")
            if u.path == "/icon-live.png":
                return self._file(ROOT / "icon-live.png", "image/png")
            if u.path == "/icon.png":
                return self._file(ROOT / "icon.png", "image/png")
            if u.path == "/api/latest":
                return self._file(data / "latest.json", "application/json; charset=utf-8")
            if u.path == "/api/dates":
                ds = sorted(p.stem for p in data.glob("????-??-??.json"))
                return self._json(ds)
            if u.path == "/api/day":
                d = (q.get("date") or [""])[0]
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                    return self._json({"error": "日期格式不对"}, 400)
                return self._file(data / f"{d}.json", "application/json; charset=utf-8")
            if u.path == "/api/notes":
                p = data / "notes.json"
                return self._json(json.loads(p.read_text(encoding="utf-8")) if p.exists() else {})
            return self._json({"error": "not found"}, 404)

        def do_POST(self):
            if not self._local() or self.headers.get("X-Fupan") != "1":
                return self._json({"error": "forbidden"}, 403)
            if urlparse(self.path).path == "/api/ai":
                return self._ai_post()
            if urlparse(self.path).path != "/api/notes":
                return self._json({"error": "not found"}, 404)
            n = min(int(self.headers.get("Content-Length") or 0), 200_000)
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8"))
                d = str(body.get("date", ""))
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                    raise ValueError("日期格式不对")
                row = {k: str(body.get(k, ""))[:20000] for k in ("picks", "plan", "review")}
                row["saved_at"] = str(body.get("saved_at", ""))[:40]
                with lock:
                    p = data / "notes.json"
                    allv = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
                    allv[d] = row
                    tmp = p.with_suffix(".tmp")
                    tmp.write_text(json.dumps(allv, ensure_ascii=False, indent=1), encoding="utf-8")
                    tmp.replace(p)
                return self._json({"ok": True})
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)[:100]}, 400)

    def _ai_post(self):
        """AI 切换台的操作：设首选、改顺序、选模型、停用 / 恢复、改每日上限"""
        from . import aiswitch
        n = min(int(self.headers.get("Content-Length") or 0), 20_000)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            if not db_ref:
                raise ValueError("数据库不可用")
            _s, msg = aiswitch.apply(db_ref[0], body)
            log.info("AI 切换台：%s", msg)
            try:  # 切换记录推到微信，方便以后查
                from .push import Pusher
                Pusher(cfg, db_ref[0]).send(f"【AI切换】{msg[:40]}", f"### 【AI切换】\n\n{msg}", "system")
            except Exception as e:  # noqa: BLE001
                log.warning("切换通知没推出去：%s", e)
            from .llm import Kimi
            return self._json({"ok": True, "msg": msg, "status": aiswitch.status(cfg, db_ref[0], Kimi(cfg, db_ref[0]))})
        except Exception as e:  # noqa: BLE001
            return self._json({"error": str(e)[:200]}, 400)

    H._ai_post = _ai_post
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, name="fupan_web", daemon=True)
    t.start()
    log.info("本机复盘工作台已启动：http://127.0.0.1:%d", port)
    return srv


# ---------------- 生成桌面应用 ----------------
SCRIPT = r'''set u to "http://127.0.0.1:%d%s"
set chromePath to "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
try
	do shell script "test -x " & quoted form of chromePath
	do shell script quoted form of chromePath & " --app=" & u & " --window-size=1440,900 > /dev/null 2>&1 &"
on error
	open location u
end try
'''


def make_icon(png: Path, live: bool = False):
    """生成一个深色科技风图标（复盘：三条递进的柱子 + 折线；看盘：雷达）"""
    from PIL import Image, ImageDraw, ImageFilter

    S = 1024
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(bg)
    d.rounded_rectangle([40, 40, S - 40, S - 40], radius=220, fill=(8, 14, 28, 255), outline=(0, 229, 255, 255), width=14)
    for i in range(1, 8):  # 网格
        x = 40 + i * (S - 80) // 8
        d.line([(x, 120), (x, S - 120)], fill=(0, 229, 255, 28), width=3)
        d.line([(120, x), (S - 120, x)], fill=(0, 229, 255, 28), width=3)
    img = Image.alpha_composite(img, bg)
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    if live:  # 雷达：同心圆 + 扫描扇形 + 光点
        c = S // 2
        for r_, a in ((330, 255), (230, 200), (130, 160)):
            g.ellipse([c - r_, c - r_, c + r_, c + r_], outline=(0, 229, 255, a), width=14)
        g.pieslice([c - 330, c - 330, c + 330, c + 330], start=-90, end=-30, fill=(0, 229, 255, 110))
        g.line([(c, c), (c + 286, c - 165)], fill=(255, 255, 255, 255), width=18)
        for (x, y, col) in ((c + 150, c - 190, (255, 61, 113)), (c - 160, c + 90, (0, 227, 160)), (c + 60, c + 200, (255, 179, 0))):
            g.ellipse([x - 34, y - 34, x + 34, y + 34], fill=col + (255,))
        blur = glow.filter(ImageFilter.GaussianBlur(26))
        img = Image.alpha_composite(img, blur)
        img = Image.alpha_composite(img, glow)
        png.parent.mkdir(parents=True, exist_ok=True)
        img.save(png)
        return
    bars = [((230, 600, 350, 800), (0, 229, 255)), ((450, 470, 570, 800), (124, 77, 255)), ((670, 330, 790, 800), (255, 61, 113))]
    for box, c in bars:
        g.rounded_rectangle(box, radius=24, fill=c + (255,))
    pts = [(250, 520), (510, 390), (730, 250), (800, 210)]
    g.line(pts, fill=(255, 255, 255, 255), width=26, joint="curve")
    for p in pts[:3]:
        g.ellipse([p[0] - 26, p[1] - 26, p[0] + 26, p[1] + 26], fill=(255, 255, 255, 255))
    blur = glow.filter(ImageFilter.GaussianBlur(28))
    img = Image.alpha_composite(img, blur)
    img = Image.alpha_composite(img, glow)
    png.parent.mkdir(parents=True, exist_ok=True)
    img.save(png)


def make_icon_ai(png: Path):
    """AI 切换台图标：深色底 + 三个拨动开关（青、紫、粉），一个拨到右边"""
    from PIL import Image, ImageDraw, ImageFilter

    S = 1024
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(bg)
    d.rounded_rectangle([40, 40, S - 40, S - 40], radius=220, fill=(8, 14, 28, 255), outline=(0, 229, 255, 255), width=14)
    img = Image.alpha_composite(img, bg)
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    rows = [(300, (0, 229, 255), True), (512, (124, 77, 255), False), (724, (255, 61, 113), False)]
    for y, c, on in rows:
        g.rounded_rectangle([230, y - 70, 794, y + 70], radius=70, outline=c + (255,), width=16,
                            fill=c + (90,) if on else (0, 0, 0, 0))
        x = 724 if on else 300
        g.ellipse([x - 54, y - 54, x + 54, y + 54], fill=(255, 255, 255, 255) if on else c + (255,))
    blur = glow.filter(ImageFilter.GaussianBlur(24))
    img = Image.alpha_composite(img, blur)
    img = Image.alpha_composite(img, glow)
    png.parent.mkdir(parents=True, exist_ok=True)
    img.save(png)


def make_app(cfg, port: int = 8848, kind: str = "fupan") -> dict:
    live = kind == "live"
    ai = kind == "ai"
    app_name = "AI切换台" if ai else ("实时看盘台" if live else APP_NAME)
    path = "/ai" if ai else ("/live" if live else "/")
    out = {"steps": []}
    build = Path(cfg.data_dir) / "fupan" / ("app_ai" if ai else ("app_live" if live else "app"))
    build.mkdir(parents=True, exist_ok=True)
    png = ROOT / ("icon-ai.png" if ai else ("icon-live.png" if live else "icon.png"))
    try:
        make_icon_ai(png) if ai else make_icon(png, live)
        out["steps"].append("图标已生成")
    except Exception as e:  # noqa: BLE001
        out["steps"].append(f"图标生成失败：{e}")
    app = build / f"{app_name}.app"
    scpt = build / "launch.applescript"
    scpt.write_text(SCRIPT % (port, path), encoding="utf-8")
    if app.exists():
        shutil.rmtree(app, ignore_errors=True)
    p = subprocess.run(["/usr/bin/osacompile", "-o", str(app), str(scpt)], capture_output=True, text=True, timeout=60)
    out["steps"].append(f"osacompile code={p.returncode} {p.stderr[-200:]}")
    if png.exists() and app.exists():
        iconset = build / "icon.iconset"
        shutil.rmtree(iconset, ignore_errors=True)
        iconset.mkdir()
        for s in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                px = s * scale
                name = f"icon_{s}x{s}{'@2x' if scale == 2 else ''}.png"
                subprocess.run(["/usr/bin/sips", "-z", str(px), str(px), str(png), "--out", str(iconset / name)],
                               capture_output=True, timeout=60)
        icns = build / "applet.icns"
        r = subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(icns)], capture_output=True,
                           text=True, timeout=60)
        out["steps"].append(f"iconutil code={r.returncode} {r.stderr[-200:]}")
        if icns.exists():
            shutil.copy(icns, app / "Contents" / "Resources" / "applet.icns")
            subprocess.run(["/usr/bin/touch", str(app)], timeout=10)
    if app.exists():  # 改了图标要重新签名，否则 Apple 芯片的 Mac 会提示"已损坏"
        r = subprocess.run(["/usr/bin/codesign", "--force", "--deep", "--sign", "-", str(app)], capture_output=True,
                           text=True, timeout=60)
        out["steps"].append(f"codesign code={r.returncode} {r.stderr[-200:]}")
        r = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", str(app)], capture_output=True, text=True, timeout=60)
        out["steps"].append(f"verify code={r.returncode} {r.stderr[-200:]}")
    for dest in (Path.home() / "Applications", Path.home() / "Desktop"):
        try:
            dest.mkdir(exist_ok=True)
            target = dest / f"{app_name}.app"
            if target.exists():
                shutil.rmtree(target)
            subprocess.run(["/usr/bin/ditto", str(app), str(target)], check=True, capture_output=True, timeout=60)
            out["steps"].append(f"已放到 {target}")
        except Exception as e:  # noqa: BLE001
            out["steps"].append(f"放到 {dest} 失败：{str(e)[:160]}")
    return out
