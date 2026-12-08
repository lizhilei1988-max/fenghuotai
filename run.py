#!/usr/bin/env python3
"""烽火台 · A 股个股实时情报监控与推送 · 命令入口

第一次安装：
  python3 run.py setup               问答式填写：股票、AI 接口、微信推送、X 接法（也可以全部用参数给，见下）
  python3 run.py setup-feishu        列出你加入的飞书群，选要监控的
  python3 run.py draft-profile       让 AI 起草这只股票的行业知识卡和关键词表
  python3 run.py x-routine           生成给 Grok Bot 等助手的"搜 X"例行任务说明（X 用 inbox 接法时）
  python3 run.py app                 在桌面生成三个图标：三图复盘工作台、实时看盘台、AI切换台（仅 Mac）

常用命令：
  python3 run.py run                 启动监控（launchd 用的就是这条）
  python3 run.py check               逐项检查配置和各来源是否连得通
  python3 run.py feishu-chats        列出你加入的飞书群（原始输出）
  python3 run.py test-push           发一条测试消息到微信
  python3 run.py once feishu         手动跑一次某个来源（feishu/xueqiu/announcement/sse_qa/x_inbox/quotes/judge）
  python3 run.py report evening      立刻生成一份报告（morning/noon/close/evening/weekly/feishu/xueqiu）
  python3 run.py status              查看运行状态、今日数据量、额度用量
  python3 run.py ask "今天为什么跌"   用数据库里的信息回答问题
  python3 run.py xueqiu-test         测试雪球能不能读到（成功会自动打开雪球采集）
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from monitor.scheduler import Scheduler, build  # noqa: E402
from monitor.timeutil import fmt, now_bj, ts  # noqa: E402
from monitor import stock  # noqa: E402


def setup_logging(cfg):
    level = getattr(logging, str(cfg.get("general", "log_level", "INFO")).upper(), logging.INFO)
    fmt_ = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    root = logging.getLogger()
    root.setLevel(level)
    fh = logging.handlers.RotatingFileHandler(cfg.data_dir / "logs" / "monitor.log", maxBytes=10_000_000,
                                              backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt_)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt_)
    root.handlers = [fh, sh]


def cmd_check(ctx, pusher, health, reporter):
    """逐项检查。没打开的来源显示"未启用"，不算错"""
    from monitor.collectors.announcements import AnnouncementCollector
    from monitor.collectors.feishu import FeishuCollector
    from monitor.collectors.quotes import QuoteCollector

    cfg = ctx.cfg
    print(f"配置文件：{cfg.path}\n数据目录：{cfg.data_dir}\n关注股票：{stock.name(cfg)}（{stock.ts_code(cfg)}）\n")
    bad = []

    def line(ok, name, detail=""):
        print(f"{'✅' if ok else '❌'} {name}  {detail}")
        if not ok:
            bad.append(name)

    def off(name, how):
        print(f"⚪ {name}  未启用（{how}）")

    k = ctx.kimi.kimi
    line(bool(k.key), f"AI 接口密钥（{k.label}）", f"地址 {k.base}，模型 {k.model or '未填'}")
    if k.key:
        try:
            out = ctx.kimi.chat("你是助手", "只回复：OK", max_tokens=20, purpose="report")
            m = ctx.kimi.last_meta()
            line("OK" in out.upper(), "AI 调用", f"{m.get('provider', '')} 回复：{out.strip()[:30]}")
        except Exception as e:  # noqa: BLE001
            line(False, "AI 调用", str(e)[:160])
    line(bool(cfg.get("wxpusher", "app_token")) and bool(cfg.get("wxpusher", "uids") or cfg.get("wxpusher", "topic_ids")),
         "微信推送 WxPusher 配置", "用 python3 run.py test-push 发一条试试")
    if cfg.get("feishu", "enabled", False):
        line(bool(cfg.get("feishu", "chats")), "飞书群列表", f"{len(cfg.get('feishu', 'chats', []))} 个群")
        if cfg.get("feishu", "chats"):
            try:
                n = FeishuCollector(ctx)._run_chat(cfg.get("feishu", "chats")[0])
                line(True, "飞书读取", f"第一个群新增 {n} 条")
            except Exception as e:  # noqa: BLE001
                line(False, "飞书读取", str(e)[:200])
    else:
        off("飞书群", "python3 run.py setup-feishu")
    mode = cfg.get("x", "mode", "off")
    if mode == "api":
        line(bool(cfg.get("x", "xai_api_key")), "X（api 接法）xAI API key",
             f"关注账号 {len(cfg.get('x', 'accounts', []) or [])} 个")
    elif mode == "inbox":
        line(cfg.x_inbox.exists(), "X（收件箱接法）文件夹", f"{cfg.x_inbox}；例行任务说明：python3 run.py x-routine")
    else:
        off("X", "config.toml 的 [x] mode")
    try:
        rows = QuoteCollector(ctx).fetch()
        line(bool(rows), "实时行情", f"{len(rows)} 个标的")
    except Exception as e:  # noqa: BLE001
        line(False, "实时行情", str(e)[:150])
    if cfg.get("announcements", "enabled", True):
        try:
            n = AnnouncementCollector(ctx).run()
            line(True, "公司公告", f"新增 {n} 条")
        except Exception as e:  # noqa: BLE001
            line(False, "公司公告", str(e)[:150])
    if cfg.get("xueqiu", "enabled", False):
        try:
            from monitor.collectors.xueqiu import XueqiuCollector
            n = XueqiuCollector(ctx).run()
            line(True, "雪球", f"新增 {n} 条")
        except Exception as e:  # noqa: BLE001
            line(False, "雪球", str(e)[:150])
    else:
        off("雪球", "可选，见 docs/信息来源接入.md")
    if cfg.get("api", "vision_enabled", False) or cfg.get("kimi", "vision_enabled", False):
        try:
            import ocrmac  # noqa: F401
            line(True, "图片本地识字 ocrmac")
        except ImportError:
            line(False, "图片本地识字 ocrmac", "pip install ocrmac（仅 Mac）")
    print("\n" + ("全部正常。" if not bad else f"有 {len(bad)} 项要处理：{'、'.join(bad)}"))
    return not bad


def cmd_status(ctx):
    db = ctx.db
    start = int(now_bj().replace(hour=0, minute=0, second=0).timestamp())
    print(f"北京时间 {now_bj():%Y-%m-%d %H:%M}，时段：{ctx.cal.session()}")
    print("\n今日采集：")
    for r in db.q("SELECT source, COUNT(*) n FROM items WHERE created_at>? GROUP BY source", (start,)):
        print(f"  {r['source']}: {r['n']}")
    print("\n今日分级：")
    for r in db.q("SELECT level, COUNT(*) n FROM items WHERE created_at>? AND stage='judged' GROUP BY level", (start,)):
        print(f"  {r['level']}: {r['n']}")
    pend = db.one("SELECT COUNT(*) n FROM items WHERE stage='new'")["n"]
    print(f"\n待判断：{pend} 条")
    print(f"今日推送：{db.one('SELECT COUNT(*) n FROM pushes WHERE ts>?', (start,))['n']} 条")
    print(f"{ctx.kimi.kimi.label} 近 5 小时：{ctx.kimi.used_5h()} / {ctx.kimi.per_5h} 次；今日看图 {db.usage('vision')} 次")
    print("\n各来源：")
    for r in db.q("SELECT * FROM health"):
        st = "异常" if (r["consecutive_errors"] or 0) >= 3 else "正常"
        print(f"  {r['source']}: {st}，最近成功 {fmt(r['last_ok']) if r['last_ok'] else '—'}，"
              f"今日 {r['today_count'] or 0} 条" + (f"，最近错误：{r['last_error'][:60]}" if r["last_error"] else ""))


def cmd_ask(ctx, question: str):
    db = ctx.db
    rows = db.q(
        """SELECT source, channel, author, ts, level, credibility, impact, summary, text FROM items
           WHERE ts>? AND (level IN ('red','yellow','blue') OR priority=1) ORDER BY ts DESC LIMIT 200""",
        (ts() - 3 * 86400,),
    )
    data = [{"时间": fmt(r["ts"] or 0), "来源": f"{r['source']}·{r['channel']}", "等级": r["level"],
             "可信度": r["credibility"], "影响": r["impact"], "内容": r["summary"] or (r["text"] or "")[:200]}
            for r in rows]
    out = ctx.kimi.chat(
        f"你是{stock.name(ctx.cfg)}研究助理。只依据给出的近 3 天信息回答，不得编造；信息不足就直说。\n"
        + stock.knowledge_card(ctx.cfg),
        f"问题：{question}\n\n近 3 天信息：\n{json.dumps(data, ensure_ascii=False)}",
        max_tokens=2000, purpose="report",
    )
    print(out)


def set_xueqiu_config(path: Path, **kv) -> None:
    """改 config.toml 里 [xueqiu] 段的几个值（没有就加上），改完校验格式"""
    import re
    import tomllib

    s = path.read_text(encoding="utf-8")
    m = re.search(r"^\[xueqiu\][^\n]*\n((?:(?!^\[).*\n?)*)", s, re.M)
    if not m:
        s = s.rstrip("\n") + "\n\n[xueqiu]\n"
        m = re.search(r"^\[xueqiu\][^\n]*\n((?:(?!^\[).*\n?)*)", s, re.M)
    body = m.group(1)
    for k, v in kv.items():
        line = f"{k} = {json.dumps(v, ensure_ascii=False)}"
        body, n = re.subn(rf"^{k}\s*=.*$", line, body, count=1, flags=re.M)
        if not n:
            body = line + "\n" + body
    s2 = s[:m.start(1)] + body + s[m.end(1):]
    tomllib.loads(s2)
    path.write_text(s2, encoding="utf-8")


def cmd_xueqiu_test(ctx) -> bool:
    """逐个试雪球的读取方式；有一种能读到帖子，就在 config.toml 里打开雪球采集"""
    import time as _t

    from monitor.collectors.xueqiu import XueqiuCollector, check, strip_html

    c = XueqiuCollector(ctx)
    sym = stock.xq_symbol(ctx.cfg)
    print("Google Chrome：", c.chrome() or "没找到")
    try:
        import playwright  # noqa: F401
        print("Playwright：已安装")
    except ImportError:
        print("Playwright：没装（可选；Chrome 无头模式不行时再装）")
    print("浏览器资料目录：", c.profile())
    print()
    works = []
    for name, fn in c.fetchers(force_all=True):
        t0 = _t.time()
        try:
            d = check(fn([c.params(sym, "time", 5)])[0])
            posts = d.get("list", [])
            print(f"✅ {name}：读到 {len(posts)} 条（{_t.time() - t0:.1f} 秒）")
            if posts:
                print("   最新一条：", strip_html(posts[0].get("text") or posts[0].get("description") or "")[:60])
                works.append(name)
        except Exception as e:  # noqa: BLE001
            print(f"❌ {name}：{str(e)[:220]}（{_t.time() - t0:.1f} 秒）")
    print()
    if not works:
        print("都没读到。可以把这次的输出发给帮你部署的 AI 助手，或到项目的 Issues 提问。")
        return False
    mode = "auto" if "requests" in works else "browser"
    set_xueqiu_config(ctx.cfg.path, enabled=True, mode=mode)
    print(f"✅ 已在 config.toml 打开雪球采集（读取方式：{'先普通请求' if mode == 'auto' else '浏览器'}），"
          "监控程序会在 1 分钟内自动重启并开始读雪球")
    return True


def main():
    ap = argparse.ArgumentParser(description="烽火台 · A 股个股实时情报监控与推送",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("cmd", choices=["setup", "setup-feishu", "draft-profile", "x-routine", "app", "run", "check",
                                    "feishu-chats", "test-push", "once", "report", "status", "ask", "xueqiu-test"])
    ap.add_argument("arg", nargs="?")
    from monitor import __version__
    ap.add_argument("--version", action="version", version=f"烽火台 fenghuotai {__version__}")
    ap.add_argument("--config", default=None, help="配置文件路径，默认是项目里的 config.toml")
    g = ap.add_argument_group("setup 用的参数（都给齐就不用问答，适合 AI 助手或脚本）")
    g.add_argument("--stock", help="股票代码，如 600519")
    g.add_argument("--name", help="股票简称，如 贵州茅台")
    g.add_argument("--provider", choices=["xai", "deepseek", "openai", "kimi"],
                   help="一键选用常见 AI 服务商预设（如 xai 会自动填 https://api.x.ai/v1 并默认开启 X 的 x_search）")
    g.add_argument("--api-base", help="AI 接口地址（OpenAI 兼容），如 https://api.x.ai/v1")
    g.add_argument("--api-model", help="模型名")
    g.add_argument("--api-key", help="AI 接口的 API key")
    g.add_argument("--api-name", help="AI 接口在页面上显示的名字，如 DeepSeek")
    g.add_argument("--wx-token", help="WxPusher 的 appToken")
    g.add_argument("--wx-uid", help="WxPusher 的 UID，多个用逗号隔开")
    g.add_argument("--x-mode", choices=["api", "inbox", "off"], help="X 的接法")
    g.add_argument("--xai-key", help="xAI API key（X 用 api 接法时）")
    g.add_argument("--x-accounts", help="你关注的 X 账号，逗号隔开，如 @nvidia,@somebody")
    g.add_argument("--x-topics", help="搜 X 的关键词，一句话")
    f = ap.add_argument_group("setup-feishu 用的参数")
    f.add_argument("--all", action="store_true", help="选全部群")
    f.add_argument("--chats", help="要监控的群 id，逗号隔开，如 oc_xxx,oc_yyy")
    f.add_argument("--match", help="按群名关键词选，逗号隔开")
    f.add_argument("--trusted", help="群里可信的发言人（显示名），逗号隔开")
    a = ap.parse_args()

    from monitor import setup as setup_mod
    if a.cmd == "setup":
        setup_mod.basic(a)
        return
    if a.cmd == "setup-feishu":
        setup_mod.feishu(a)
        return
    if a.cmd == "draft-profile":
        setup_mod.draft_profile(a)
        return
    if a.cmd == "x-routine":
        from monitor.config import Config
        print(setup_mod.x_routine(Config(a.config)))
        return
    if a.cmd == "app":
        from monitor import web
        from monitor.config import Config
        cfg = Config(a.config)
        for kind in ([a.arg] if a.arg else ["fupan", "live", "ai"]):
            r = web.make_app(cfg, int(cfg.get("fupan", "port", 8848)), kind)
            print(kind, "→", r.get("app") or r)
        return

    if a.cmd == "run":
        s = Scheduler(a.config)
        setup_logging(s.ctx.cfg)
        s.run()
        return
    ctx, pusher, health, reporter = build(a.config)
    setup_logging(ctx.cfg)
    if a.cmd == "check":
        sys.exit(0 if cmd_check(ctx, pusher, health, reporter) else 1)
    elif a.cmd == "feishu-chats":
        from monitor.collectors.feishu import FeishuCollector
        print(FeishuCollector(ctx).list_chats())
    elif a.cmd == "test-push":
        ok = pusher.send(f"【测试】烽火台 · {stock.name(ctx.cfg)}", "### 【测试】\n\n收到这条说明微信推送已配置成功。", "system")
        print("推送成功" if ok else "推送失败，请检查 WxPusher 配置")
    elif a.cmd == "once":
        s = Scheduler(a.config)
        name = a.arg or "feishu"
        if name == "quotes":
            print(s.quotes.run())
        elif name == "judge":
            print(f"判断 {s.judge.run()} 条")
            s.pusher.dispatch(s.session())
        else:
            print(f"新增 {s.collectors[name].run()} 条")
    elif a.cmd == "report":
        kind = a.arg or "evening"
        {"morning": reporter.morning, "noon": reporter.noon, "close": reporter.close, "evening": reporter.evening,
         "weekly": reporter.weekly,
         "feishu": lambda: reporter.feishu_digest("手动"), "xueqiu": lambda: reporter.xueqiu_digest("手动")}[kind]()
        print("已生成并推送")
    elif a.cmd == "status":
        cmd_status(ctx)
    elif a.cmd == "ask":
        cmd_ask(ctx, a.arg or "今天有什么重要消息？")
    elif a.cmd == "xueqiu-test":
        cmd_xueqiu_test(ctx)


if __name__ == "__main__":
    main()
