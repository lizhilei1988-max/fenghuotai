"""系统健康：外部心跳、各来源断流报警、飞书登录失效、AI 额度报警"""
from __future__ import annotations

import logging

import requests

from .timeutil import TRADING, fmt, ts

log = logging.getLogger(__name__)

NAMES = {"sec": "SEC公告", "feishu": "飞书群", "xueqiu": "雪球", "x": "X", "announcement": "公司公告",
         "sse_qa": "e互动", "quotes": "实时行情", "judge": "AI 判断"}
NET_WORDS = ("wrong_version_number", "wrong version number", "transport", "httpsconnectionpool", "max retries",
             "sslerror", "connectionerror", "connection reset", "timed out", "name resolution", "服务器断开连接",
             '"type": "network"')
NET_SOURCES = ("feishu", "quotes", "announcement", "sse_qa", "xueqiu", "sec")
AUTH_WORDS = ("auth", "token", "login", "unauthorized", "授权", "登录", "过期", "99991663", "99991677")


class Health:
    def __init__(self, ctx, pusher):
        self.ctx = ctx
        self.db = ctx.db
        self.pusher = pusher
        self.cool = int(ctx.cfg.get("health", "alert_cooldown_minutes", 60))

    def heartbeat(self):
        url = self.ctx.cfg.get("health", "heartbeat_url", "")
        if not url:
            return
        try:
            requests.get(url, timeout=10)
        except Exception as e:  # noqa: BLE001
            log.warning("心跳发送失败：%s", e)

    def _net_down(self) -> bool:
        """最近 60 分钟内是否已判定为整体网络异常"""
        return ts() - (self.db.get_state("net_down_at") or 0) < 3600

    def record_error(self, source: str, err: str):
        self.db.health_err(source, err)
        row = self.db.one("SELECT consecutive_errors FROM health WHERE source=?", (source,))
        n = row["consecutive_errors"] if row else 1
        low = err.lower()
        # 多个联网来源同时出现网络类错误 → 合并成一条"网络异常"提醒，不再逐个报
        if source in NET_SOURCES and any(w in low for w in NET_WORDS):
            self.db.set_state(f"net_err:{source}", ts())
            recent = [s for s in NET_SOURCES if ts() - (self.db.get_state(f"net_err:{s}") or 0) < 600]
            if len(recent) >= 2 or self._net_down():
                if not self._net_down():
                    self.db.set_state("net_down_at", ts())
                    names = "、".join(NAMES.get(s, s) for s in recent)
                    self.pusher.system(
                        "network",
                        f"网络异常：{names}同时连不上外网（加密连接被拦截或断开）。\n\n"
                        "最常见的原因是 VPN / 回国加速软件开着全局或增强模式。请检查网络设置，"
                        "恢复后系统会自动补读这段时间的消息，不会丢。",
                        self.cool,
                    )
                return
        if source == "feishu" and any(w in low for w in AUTH_WORDS):
            self.pusher.system(
                "feishu_auth",
                "飞书登录授权可能已失效，群消息暂时读不到。\n\n请在 Mac 终端执行：`lark-cli auth login --recommend`，"
                f"完成浏览器授权后系统会自动恢复。\n\n错误信息：{err[:200]}",
                self.cool,
            )
        elif n == 3:
            self.pusher.system(
                f"err_{source}",
                f"{NAMES.get(source, source)}连续 3 次采集失败，可能被限制访问或登录失效。\n\n错误信息：{err[:300]}",
                self.cool,
            )

    def check(self, session: str):
        now = ts()
        if self._net_down():
            bad = self.db.one(
                f"SELECT COUNT(*) n FROM health WHERE consecutive_errors>0 AND last_error_ts>? AND source IN ({','.join('?' * len(NET_SOURCES))})",
                (now - 900, *NET_SOURCES))["n"]
            if bad:
                return  # 网络异常期间不再发各来源的断流提醒
            self.db.set_state("net_down_at", 0)  # 已恢复
            self.pusher.system("network_ok", "网络已恢复，各来源正常采集，断网期间的消息已自动补读。", 30)
        # 行情：盘中 2 分钟无更新
        if self.ctx.cal.in_continuous_auction() and self.ctx.cfg.get("quotes", "enabled", True):
            q = self.db.one("SELECT MAX(ts) t FROM quotes")
            if not q["t"] or now - q["t"] > 120:
                self.pusher.system("quotes_stale", "盘中行情已超过 2 分钟没有更新，行情连接可能断开（程序会自动重连）。", self.cool)
        # 飞书：盘中 8 个群合计 30 分钟无新消息
        if session == TRADING and self.ctx.cfg.get("feishu", "chats"):
            r = self.db.one("SELECT MAX(ts) t FROM items WHERE source='feishu'")
            if r["t"] and now - r["t"] > 1800:
                h = self.db.one("SELECT last_ok FROM health WHERE source='feishu'")
                ok_recent = h and h["last_ok"] and now - h["last_ok"] < 300
                self.pusher.system(
                    "feishu_quiet",
                    f"飞书群已 {int((now - r['t']) / 60)} 分钟没有新消息。"
                    + ("拉取本身正常，可能只是群里很安静。" if ok_recent else "拉取也失败了，请检查 lark-cli 登录状态。"),
                    max(self.cool, 90),
                )
        # X：收件箱模式下，外部助手（如 Grok Bot）没有按时交文件
        if self.ctx.cfg.get("x", "mode", "off") == "inbox":
            last = self.db.get_state("x_inbox_last_file") or self.db.get_state("started_at") or now
            limit = self.ctx.cfg.get("x", "stale_minutes_trading" if session == TRADING else "stale_minutes_other",
                                     45 if session == TRADING else 180)
            if now - last > limit * 60:
                self.pusher.system(
                    "x_stale",
                    f"X 收件箱已超过 {int((now - last) / 60)} 分钟没有收到新的搜索结果。"
                    "请检查负责搜 X 的助手（如 Grok Bot）的例行任务是否在运行、额度是否用完。",
                    self.cool,
                )
        # AI 额度长时间受阻
        blocked = self.db.get_state("kimi_budget_blocked_since")
        if blocked and now - blocked > 1800:
            self.pusher.system(
                "kimi_budget",
                self._kimi_text(),
                self.cool,
            )

    def _kimi_text(self) -> str:
        why = self.db.get_state("kimi_budget_reason") or "额度用到上限"
        t = (f"AI 调用受限已超过 30 分钟。原因：{why}。"
             "期间新消息先存着，恢复后自动补判，不会丢；命中关键词表优先级的消息和大盘重大消息会按关键词先推送。")
        if "本系统自设" in why:
            t += "如果服务商的额度其实还有，可在 config.toml 的 [api] 调高 requests_per_5h。"
        elif "429" in why:
            t += "这是服务商那边的限流，不是误报；可到服务商控制台查看额度。"
        return t

    def summary(self) -> dict:
        out = {}
        off = set()
        if not self.ctx.cfg.get("xueqiu", "enabled", True):
            off.add("xueqiu")
        if not self.ctx.cfg.get("announcements", "sse_interaction", True):
            off.add("sse_qa")
        for src in sorted(off):
            out[NAMES.get(src, src)] = "已停用"
        for r in self.db.q("SELECT * FROM health"):
            if r["source"] in off:
                continue  # 停用的来源不显示旧报错
            name = NAMES.get(r["source"], r["source"])
            if r["consecutive_errors"] and r["consecutive_errors"] >= 3:
                out[name] = f"异常（{r['last_error'][:40] if r['last_error'] else ''}）"
            elif r["last_ok"]:
                out[name] = f"正常，今日新增 {r['today_count'] or 0} 条，最近成功 {fmt(r['last_ok'])}"
        return out
