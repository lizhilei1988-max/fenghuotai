"""调度：三条工作线（行情、采集、AI），按北京时间和交易时段自动调整频率"""
from __future__ import annotations

import json
import logging
import threading
import time
import traceback
from datetime import datetime
from datetime import time as dtime
from pathlib import Path

from .anomaly import AnomalyDetector
from .collectors.announcements import AnnouncementCollector, SseQaCollector
from .collectors.base import Ctx
from .collectors.feishu import FeishuCollector
from .collectors.quotes import QuoteCollector
from .collectors.sec import SecCollector
from .collectors.x_source import XApiCollector, XInboxCollector
from .config import Config, Keywords
from .db import DB
from .health import Health
from .judge import Judge
from .llm import AIRouter, Kimi
from .push import Pusher
from .reports import Reporter
from .timeutil import AFTER, NIGHT, TRADING, Calendar, fmt, now_bj, ts

log = logging.getLogger("scheduler")

# 各来源在 盘中 / 盘后 / 深夜 的采集间隔（秒），None = 不采
INTERVALS = {
    "feishu": {TRADING: 60, AFTER: 300, NIGHT: 1800},
    "xueqiu": {TRADING: 300, AFTER: 1800, NIGHT: 3600},
    "announcement": {TRADING: 300, AFTER: 900, NIGHT: 3600},
    "sse_qa": {TRADING: 1800, AFTER: 3600, NIGHT: None},
    "x_inbox": {TRADING: 60, AFTER: 120, NIGHT: 300},
    "x_api": {TRADING: 600, AFTER: 1800, NIGHT: 3600},
    "sec": {TRADING: 900, AFTER: 600, NIGHT: 600},  # 美股公告多在北京时间晚上和凌晨发布
}


def build(config_path=None):
    cfg = Config(config_path)
    db = DB(cfg.db_path)
    kw = Keywords()
    kimi = AIRouter(cfg, db, Kimi(cfg, db))  # 每个环节按 AI 切换台里的顺序调用各家 AI
    try:
        from . import aiswitch
        aiswitch.refresh_labels(cfg)
    except Exception:  # noqa: BLE001
        pass
    cal = Calendar(cfg.get("calendar", "holidays", []))
    ctx = Ctx(cfg=cfg, db=db, kw=kw, kimi=kimi, cal=cal)
    pusher = Pusher(cfg, db)
    pusher.kimi = kimi  # 红色消息深度分析用
    kimi.notify = lambda key, text: pusher.system(key, text, 180)  # 某家 AI 暂停、自动换下一家时通知
    ctx.pusher = pusher
    health = Health(ctx, pusher)
    reporter = Reporter(ctx, pusher, health)
    return ctx, pusher, health, reporter


class Scheduler:
    def __init__(self, config_path=None):
        self.ctx, self.pusher, self.health, self.reporter = build(config_path)
        c = self.ctx
        self.collectors = {
            "feishu": FeishuCollector(c),
            "xueqiu": XueqiuLazy(c),
            "announcement": AnnouncementCollector(c),
            "sse_qa": SseQaCollector(c),
            "x_inbox": XInboxCollector(c),
            "x_api": XApiCollector(c),
            "sec": SecCollector(c),
        }
        self.quotes = QuoteCollector(c)
        self.anomaly = AnomalyDetector(c)
        self.judge = Judge(c)
        self.last: dict[str, float] = {}
        self.stop = threading.Event()

    # ---------- 工具 ----------
    def session(self) -> str:
        return self.ctx.cal.session()

    def due(self, key: str, interval: float | None) -> bool:
        if interval is None:
            return False
        if time.time() - self.last.get(key, 0) >= interval:
            self.last[key] = time.time()
            return True
        return False

    def safe(self, name: str, fn, *a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:  # noqa: BLE001
            log.error("%s 出错：%s\n%s", name, e, traceback.format_exc(limit=3))
            self.health.record_error(name, str(e))
            return None

    # ---------- 线 1：行情 + 异动 + 推送分发 ----------
    def fast_loop(self):
        while not self.stop.is_set():
            s = self.session()
            if s == TRADING and self.quotes.enabled() and self.due("quotes", 10):
                n = self.safe("quotes", self.quotes.run)
                if n is not None:
                    self.ctx.db.health_ok("quotes", 0)
                    hits = self.safe("anomaly", self.anomaly.check) or []
                    if hits:
                        self.handle_anomaly(hits)
            if self.due("dispatch", 30):
                self.safe("push", self.pusher.dispatch, s)
                self.safe("fallback", self.fallback_push)
            if self.due("health", 300):
                self.safe("health", self.health.check, s)
            if self.due("heartbeat", int(self.ctx.cfg.get("health", "heartbeat_minutes", 5)) * 60):
                self.health.heartbeat()
            self.stop.wait(2)

    def handle_anomaly(self, hits):
        reason = self.anomaly.explain(hits)
        self.pusher.anomaly(hits, reason)
        db = self.ctx.db
        now = ts()
        desc = "；".join(h["desc"] for h in hits)
        ev = db.x(
            """INSERT INTO events(title,summary,level,impact,credibility,reason,first_ts,last_ts,sources,source_count,
               pushed_level,pushed_at) VALUES(?,?,?,?,?,?,?,?,?,1,'red',?)""",
            (f"股价异动", desc[:80], "red", "利好" if hits[0]["day_pct"] > 0 else "利空", "A", reason,
             now, now, json.dumps(["anomaly:行情"]), now),
        )
        db.add_item({"source": "anomaly", "source_id": f"{now}", "channel": "行情", "ts": now,
                     "text": f"{desc}｜原因：{reason}", "priority": 1})
        db.x("UPDATE items SET stage='judged', level='red', credibility='A', summary=?, reason=?, event_id=? "
             "WHERE source='anomaly' AND source_id=?", (desc[:80], reason, ev, f"{now}"))

    def fallback_push(self):
        """AI 额度受阻超过 10 分钟时，关键词命中的重要消息先按关键词推送，避免漏掉"""
        blocked = self.ctx.db.get_state("kimi_budget_blocked_since")
        if not blocked or ts() - blocked < 600:
            return
        if time.time() - self.last.get("fallback_sent", 0) < 1800:
            return
        rows = self.ctx.db.q(
            """SELECT * FROM items WHERE stage='new' AND (source IN ('announcement','sse_qa')
               OR kw_labels LIKE '%本体%' OR priority=1) AND created_at>? ORDER BY ts LIMIT 15""",
            (blocked - 600,),
        )
        done = set(self.ctx.db.get_state("fallback_pushed") or [])
        rows = [r for r in rows if r["id"] not in done]
        if not rows:
            return
        lines = ["### 【关键词命中·待AI判断】", "AI 额度暂时受限，以下消息命中了关键词表的重点词、大盘重大政策，或来自官方渠道，先推给你：", ""]
        for r in rows:
            lines.append(f"- [{r['channel']}｜{fmt(r['ts'] or 0)}] {(r['text'] or '')[:120]}")
        if self.pusher.send("【关键词命中·待AI判断】", "\n".join(lines), "fallback"):
            self.last["fallback_sent"] = time.time()
            self.ctx.db.set_state("fallback_pushed", sorted(done | {r["id"] for r in rows})[-500:])

    # ---------- 线 2：采集 ----------
    def collect_loop(self):
        while not self.stop.is_set():
            s = self.session()
            for name, col in self.collectors.items():
                if self.stop.is_set():
                    break
                if not col.enabled():
                    continue
                if self.due(f"col:{name}", INTERVALS[name][s]):
                    n = self.safe(col.name, col.run)
                    if n is not None:
                        self.ctx.db.health_ok(col.name, n)
                        if n:
                            log.info("%s 新增 %d 条", name, n)
            self.stop.wait(3)

    # ---------- 线 3：AI 判断 + 报告 ----------
    def ai_loop(self):
        while not self.stop.is_set():
            s = self.session()
            p = self.ctx.kimi.pressure()
            base = {TRADING: 180, AFTER: 600, NIGHT: 1800}[s]
            interval = base * (1 if p < 0.6 else 2 if p < 0.85 else 4)  # 额度越紧，间隔越长
            # 有优先消息（命中关键词表重点词、公告）时不等满间隔
            urgent = self.ctx.db.one("SELECT COUNT(*) n FROM items WHERE stage='new' AND priority=1")["n"]
            if urgent and time.time() - self.last.get("judge", 0) >= 60:
                self.last["judge"] = 0
            if self.ctx.kimi.available and self.due("judge", interval):
                n = self.safe("judge", self.judge.run)
                if n is not None:
                    self.ctx.db.health_ok("judge", n)  # 恢复正常后清掉"连续失败"，报告里不再显示异常
                if n:
                    log.info("AI 判断 %d 条", n)
                    self.safe("push", self.pusher.dispatch, s)
            if self.ctx.kimi.available and self.due("special", 60):
                k = self.safe("special", self.reporter.special_due)
                if k:
                    log.info("已推送 %d 份重大事件专报", k)
            if self.due("requests", 20):
                self.safe("requests", self.handle_requests)
            if self.due("fupan_open", 10):
                self.safe("fupan_open", self.fupan_on_open)
            self.run_reports()
            self.stop.wait(5)

    def run_reports(self):
        cfg = self.ctx.cfg
        now = now_bj()
        today = now.strftime("%Y-%m-%d")
        trading = self.ctx.cal.is_trading_day(now.date())

        def slot(key, hhmm, fn, need_trading=True, weekday=None):
            if need_trading and not trading:
                return
            if weekday is not None and now.weekday() != weekday:
                return
            hh, mm = map(int, hhmm.split(":"))
            sched = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if not (sched <= now <= sched.replace(hour=min(23, hh + 3))):
                return
            done_key = f"report_done:{key}:{today}"
            if self.ctx.db.get_state(done_key):
                return
            self.ctx.db.set_state(done_key, ts())
            log.info("生成 %s", key)
            self.safe(f"report_{key}", fn)

        mo, no, ev = (cfg.get("reports", k, d) for k, d in (("morning", "08:30"), ("noon", "11:35"), ("evening", "21:00")))
        audit_at = f"{int(ev[:2]) - 1:02d}:{ev[3:]}"
        slot("audit", audit_at, self.judge.audit, need_trading=False)
        slot("cleanup", "03:00", self.cleanup, need_trading=False)
        slot("morning", mo, self.reporter.morning)
        slot("feishu_morning", mo, lambda: self.reporter.feishu_digest("早"), need_trading=False)
        if cfg.get("xueqiu", "enabled", True):
            slot("xueqiu_morning", mo, lambda: self.reporter.xueqiu_digest("早"), need_trading=False)
        slot("noon", no, self.reporter.noon)
        slot("close", cfg.get("reports", "close", "15:35"), self.reporter.close)
        # 三图复盘 + 关注个股重点分析（后台线程跑，不耽误消息判断）
        slot("fii_open_draft", cfg.get("fupan", "open_draft", "09:33"), lambda: self.bg("fii_open_draft", self._open_draft))
        slot("fupan_close", cfg.get("fupan", "close", "15:40"), lambda: self.bg("fupan_close", self._fupan_close))
        slot("fupan_lhb", cfg.get("fupan", "lhb", "18:30"), lambda: self.bg("fupan_lhb", self._fupan_lhb))
        slot("weekly", cfg.get("reports", "weekly", "20:00"), self.reporter.weekly, need_trading=False, weekday=6)
        slot("evening", ev, self.reporter.evening)
        slot("feishu_evening", ev, lambda: self.reporter.feishu_digest("晚"), need_trading=False)
        if cfg.get("xueqiu", "enabled", True):
            slot("xueqiu_evening", ev, lambda: self.reporter.xueqiu_digest("晚"), need_trading=False)

    # ---------- 三图复盘 / 重点分析 ----------
    def bg(self, name: str, fn):
        threading.Thread(target=lambda: self.safe(name, fn), name=name, daemon=True).start()

    def _open_draft(self):
        from . import stock_ai
        stock_ai.open_draft(self.ctx)

    def _fupan_close(self):
        # 15:40 只取数、不调 AI（收盘分析和明早的开盘分析要用这份数据）；工作台开着才顺便写 AI 结论
        from . import fupan, stock_ai, web
        self.safe("fupan", fupan.run, self.ctx, None, False, web.viewing("fupan"))
        stock_ai.close_analysis(self.ctx)

    def _fupan_lhb(self):
        # 18:30 龙虎榜轮：工作台没开就跳过，打开工作台时再补（fupan_on_open）
        from . import fupan, web
        if not web.viewing("fupan"):
            log.info("三图复盘工作台没打开，跳过 18:30 龙虎榜轮，打开时再补")
            return
        self._fupan_job(lambda: fupan.run(self.ctx, None, True, True))

    def _fupan_job(self, fn):
        from . import web
        web.BUSY["fupan"] = True
        try:
            fn()
        finally:
            web.BUSY["fupan"] = False

    def fupan_on_open(self):
        """工作台打开时补齐：今天 18:30 后缺龙虎榜就整轮重跑；缺 AI 结论就补写；收盘/开盘分析没收进来就刷新文字"""
        from . import fupan, web
        if not web.viewing("fupan") or web.BUSY.get("fupan"):
            return
        now, cal = now_bj(), self.ctx.cal
        today = now.date()
        trading = cal.is_trading_day(today)
        d = today if trading and now.time() >= dtime(15, 40) else cal.prev_trading_day(today)
        p = Path(self.ctx.cfg.data_dir) / "fupan" / f"{d.isoformat()}.json"
        j = None
        if p.exists():
            try:
                j = json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                j = None
        want_lhb = d == today and now.time() >= dtime(18, 30)
        job = None
        if d == today and (j is None or (want_lhb and not (j.get("summary") or {}).get("lhb_ready"))):
            key = f"fupan_open:{d.isoformat()}:{'lhb' if want_lhb else 'base'}"
            if not self.ctx.db.get_state(key):
                self.ctx.db.set_state(key, ts())
                job = lambda: fupan.run(self.ctx, d, want_lhb, True)  # noqa: E731
        elif j is not None and not j.get("narrative"):
            key = f"fupan_open:{d.isoformat()}:ai"
            if not self.ctx.db.get_state(key):
                self.ctx.db.set_state(key, ts())
                job = lambda: fupan.refresh(self.ctx, d, True)  # noqa: E731
        elif j is not None and fupan.missing_texts(self.ctx.cfg, d, j):
            job = lambda: fupan.refresh(self.ctx, d, False)  # noqa: E731
        if job:
            log.info("三图复盘工作台已打开，补齐 %s 的数据", d)
            web.BUSY["fupan"] = True  # 先占位，避免下一轮重复触发
            self.bg("fupan_open_job", lambda: self._fupan_job(job))

    def handle_requests(self):
        """远程请求：把 JSON 放进 fupan/_request.json，这里执行白名单里的任务，结果写 _result.json"""
        from datetime import date as _date
        from pathlib import Path
        d = Path(self.ctx.cfg.data_dir) / "fupan"
        req = d / "_request.json"
        if not req.exists():
            return
        try:
            job = json.loads(req.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            job = {"task": "bad", "error": str(e)}
        req.rename(d / f"_request_{int(time.time())}.done")
        task = job.get("task")
        result = {"task": task, "started": now_bj().strftime("%Y-%m-%d %H:%M:%S")}

        def work():
            from . import devin, fupan, stock_ai
            try:
                if task == "fupan":
                    dd = _date.fromisoformat(job["date"]) if job.get("date") else None
                    result["file"] = str(fupan.run(self.ctx, dd, bool(job.get("lhb", True)), bool(job.get("narrate", True))))
                elif task == "ai_set":  # 远程切换 AI（例如让你的 AI 助手通过写请求文件帮你切）
                    from . import aiswitch
                    _s, result["msg"] = aiswitch.apply(self.ctx.db, job.get("op") or {})
                    self.pusher.send(f"【AI切换】{result['msg'][:40]}", f"### 【AI切换】\n\n{result['msg']}", "system")
                    result["status"] = aiswitch.status(self.ctx.cfg, self.ctx.db, self.ctx.kimi.kimi)
                elif task == "ai_status":
                    from . import aiswitch
                    result["status"] = aiswitch.status(self.ctx.cfg, self.ctx.db, self.ctx.kimi.kimi)
                elif task == "grok_probe":  # 探测 Grok 命令行能不能被程序调用
                    from . import grok_cli
                    result.update(grok_cli.probe(self.ctx.cfg, self.ctx.db))
                elif task == "devin_probe":
                    devin.probe(self.ctx.cfg, self.ctx.db, force=True)
                    result["status"] = self.ctx.db.get_state("devin_status")
                elif task == "fii_close":
                    result["file"] = str(stock_ai.close_analysis(self.ctx))
                elif task == "fii_open":
                    result["file"] = str(stock_ai.open_draft(self.ctx))
                elif task == "make_app":
                    from . import web
                    result.update(web.make_app(self.ctx.cfg, int(self.ctx.cfg.get("fupan", "port", 8848)), job.get("kind", "fupan")))
                elif task == "netdiag":  # 跑项目自带的「网络诊断.command」（只读，不改设置）+ 飞书登录状态
                    import subprocess as _sp
                    root = Path(__file__).resolve().parent.parent
                    r1 = _sp.run(["/bin/bash", str(root / "scripts" / "网络诊断.command")], capture_output=True, text=True,
                                 timeout=150, stdin=_sp.DEVNULL, cwd=root)
                    import shutil as _sh
                    lark = _sh.which(self.ctx.cfg.get("feishu", "cli", "lark-cli")) or str(
                        Path.home() / ".lark-cli-npm" / "bin" / "lark-cli")
                    r2 = _sp.run([lark, "auth", "status"], capture_output=True, text=True, timeout=60, stdin=_sp.DEVNULL)
                    result["diag"] = (r1.stdout or "")[-6000:] + (r1.stderr or "")[-1000:]
                    result["auth_status"] = ((r2.stdout or "") + (r2.stderr or ""))[-2000:]
                elif task == "tushare_probe":
                    from . import tushare_src
                    result["file"] = str(tushare_src.probe(self.ctx.cfg, job.get("date", "20261127")))
                elif task == "backfill":
                    from . import fupan_ts
                    result.update(fupan_ts.backfill(self.ctx, int(job.get("days", 60)), bool(job.get("only_missing"))))
                elif task == "tushare_call":  # 调一次 tushare 接口（只读），结果写进 _result.json，方便调试
                    from . import tushare_src
                    rows = tushare_src.Tushare(self.ctx.cfg).query(str(job["api"]), str(job.get("fields", "")), **(job.get("params") or {}))
                    result["rows"] = len(rows)
                    result["sample"] = rows[: int(job.get("n", 3))]
                elif task == "basics":  # 重建个股基础资料（tushare stock_basic + stock_company）
                    from . import stockinfo
                    result["file"] = str(stockinfo.build_basics(self.ctx.cfg))
                elif task == "stock":  # 调试：看某只股票的下钻详情
                    from . import stockinfo
                    result["info"] = stockinfo.get(self.ctx.cfg, self.ctx.db, str(job["code"]))
                elif task == "notify":  # 急事：以【系统】消息推到微信（同一 key 6 小时内只推一次）
                    self.pusher.system(str(job.get("key", "agent"))[:40], str(job.get("text", ""))[:1500], 360)
                    result["ok"] = True
                elif task == "push_file":  # 把 analysis 里的一份分析推到微信
                    base = (Path(self.ctx.cfg.data_dir) / "analysis").resolve()
                    f = (base / str(job.get("file", ""))).resolve()
                    if f.parent != base or not f.is_file():
                        raise ValueError("只能推送 analysis 文件夹里的文件")
                    result["ok"] = self.pusher.send(str(job.get("title", f.stem))[:60], f.read_text(encoding="utf-8"),
                                                    str(job.get("kind", "report_claude"))[:30])
                else:
                    result["error"] = "不认识的任务"
            except Exception as e:  # noqa: BLE001
                result["error"] = f"{e}\n{traceback.format_exc(limit=4)}"
            result["finished"] = now_bj().strftime("%Y-%m-%d %H:%M:%S")
            (d / "_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

        threading.Thread(target=work, name=f"req_{task}", daemon=True).start()

    def cleanup(self, keep_days: int = 30):
        """删除 30 天前下载的图片和 PDF（数据库里的文字保留），以及 90 天前的行情快照"""
        cutoff = time.time() - keep_days * 86400
        media = self.ctx.cfg.data_dir / "media"
        n = 0
        for p in media.rglob("*"):
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
                n += 1
        self.ctx.db.x("DELETE FROM quotes WHERE ts<?", (ts() - 90 * 86400,))
        log.info("清理旧附件 %d 个", n)

    def _watched_files(self):
        root = _root()
        files = list((root / "monitor").rglob("*.py")) + [root / "run.py", root / "config.toml"]
        return [f for f in files if "__pycache__" not in str(f)]

    # ---------- 启动 ----------
    def run(self):
        self.ctx.db.set_state("started_at", ts())
        log.info("监控系统启动，当前北京时间 %s，时段：%s", now_bj().strftime("%Y-%m-%d %H:%M"), self.session())
        try:
            for msg in self.ctx.db.migrate():
                log.info("历史数据修正：%s", msg)
        except Exception as e:  # noqa: BLE001
            log.error("历史数据修正失败（不影响运行）：%s", e)
        self.pusher.system("started", f"监控系统已启动（北京时间 {now_bj():%m-%d %H:%M}）。", 360)
        try:  # 反重力一次性探测（后台运行，不影响监控）
            from . import agy
            threading.Thread(target=agy.probe, args=(self.ctx.cfg.data_dir,), name="agy_probe", daemon=True).start()
        except Exception as e:  # noqa: BLE001
            log.warning("反重力探测未启动：%s", e)
        try:  # 本机复盘工作台网页（只限本机访问 127.0.0.1）
            from . import web
            self._web = web.serve(self.ctx.cfg, int(self.ctx.cfg.get("fupan", "port", 8848)), self.ctx.db)
        except Exception as e:  # noqa: BLE001
            log.warning("本机复盘工作台没启动（fupan_web）：%s", e)
        try:  # 实时看盘台：交易时段每分钟一次快照和提醒（live_loop）
            from . import live
            threading.Thread(target=live.loop, args=(self.ctx, self.stop), name="live_loop", daemon=True).start()
        except Exception as e:  # noqa: BLE001
            log.warning("实时看盘没启动：%s", e)
        try:  # 关注个股专区：交易时段每 15 秒刷新行情 / 大笔 / 逐笔 / 资金 / 点位（stock_live）
            from . import stock_live
            threading.Thread(target=stock_live.loop, args=(self.ctx, self.stop), name="stock_live", daemon=True).start()
        except Exception as e:  # noqa: BLE001
            log.warning("个股专区没启动：%s", e)
        try:  # 个股基础资料（行业/主营），每周一次，没有就建
            from . import stockinfo
            threading.Thread(target=lambda: self.safe("basics", stockinfo.ensure_basics, self.ctx.cfg), name="basics", daemon=True).start()
        except Exception as e:  # noqa: BLE001
            log.warning("个股资料没启动：%s", e)
        try:  # Devin 一次性探测（找命令行、认模型、试跑一次）；只在配置里打开 Devin 时才做
            from . import devin
            if self.ctx.cfg.get("devin", "enabled", False):
                threading.Thread(target=lambda: self.safe("devin_probe", devin.probe, self.ctx.cfg, self.ctx.db),
                                 name="devin_probe", daemon=True).start()
        except Exception as e:  # noqa: BLE001
            log.warning("Devin 探测未启动：%s", e)
        threads = [threading.Thread(target=f, name=f.__name__, daemon=True)
                   for f in (self.fast_loop, self.collect_loop, self.ai_loop)]
        for t in threads:
            t.start()
        watched = self._watched_files()
        snap = {p: p.stat().st_mtime for p in watched if p.exists()}
        try:
            while not self.stop.is_set():
                for t in threads:
                    if not t.is_alive():
                        log.error("工作线 %s 意外退出，整个程序退出并由 launchd 自动重启", t.name)
                        self.stop.set()
                # 代码或配置有更新：退出，由 launchd 自动用新代码重启
                changed = [p.name for p in watched if p.exists() and p.stat().st_mtime != snap.get(p)]
                if changed:
                    log.info("检测到文件更新 %s，自动重启以加载新版本", changed[:5])
                    self.stop.set()
                    break
                time.sleep(5)
        except KeyboardInterrupt:
            self.stop.set()
        for t in threads:
            t.join(timeout=10)


def _root():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent


class XueqiuLazy:
    """雪球采集器延迟导入（避免没装 browser_cookie3 时影响启动）"""

    name = "xueqiu"

    def __init__(self, ctx):
        from .collectors.xueqiu import XueqiuCollector
        self._c = XueqiuCollector(ctx)

    def enabled(self):
        return self._c.enabled()

    def run(self):
        return self._c.run()
