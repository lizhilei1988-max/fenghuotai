"""微信推送（WxPusher）与推送规则：红立刻、黄盘中立刻、其余定时打包、去重、防刷屏"""
from __future__ import annotations

import json
import logging
import threading

import requests

from . import stock
from .timeutil import TRADING, fmt, ts

log = logging.getLogger(__name__)

ICON = {"red": "🔴", "yellow": "🟡", "blue": "🔵", "grey": "⚪"}
TAG = {"red": "【红】", "yellow": "【黄】", "blue": "【蓝】"}
RANK = {"skipped": 0, "grey": 0, "blue": 1, "yellow": 2, "red": 3}
SRC = {"sec": "SEC公告", "feishu": "飞书", "xueqiu": "雪球", "x": "X", "tech_news": "科技新闻", "announcement": "公告",
       "sse_qa": "e互动", "anomaly": "行情"}
WX_URL = "https://wxpusher.zjiecode.com/api/send/message"


class Pusher:
    def __init__(self, cfg, db):
        self.cfg = cfg
        self.db = db
        w = cfg.section("wxpusher")
        self.token = w.get("app_token", "")
        self.uids = w.get("uids", [])
        self.topics = w.get("topic_ids", [])
        p = cfg.section("push")
        self.max_singles = int(p.get("max_singles_per_hour", 8))
        self.overflow_min = int(p.get("overflow_batch_minutes", 10))
        self.yellow_off_min = int(p.get("yellow_offhours_batch_minutes", 60))
        self.blue_min = int(p.get("blue_trading_batch_minutes", 60))
        self.name = stock.name(cfg)
        self._lock = threading.RLock()  # 防止两条工作线同时推送同一件事
        self.symbol = (cfg.get("quotes", "symbol", "") or stock.code(cfg))

    # ---------- 发送 ----------
    def send(self, title: str, content: str, kind: str) -> bool:
        chunks = _split(content, 15000)
        ok_all = True
        for i, c in enumerate(chunks):
            t = title if len(chunks) == 1 else f"{title}（{i + 1}/{len(chunks)}）"
            ok, resp = self._send_one(t, c)
            ok_all &= ok
            self.db.x(
                "INSERT INTO pushes(ts,kind,title,content,ok,resp) VALUES(?,?,?,?,?,?)",
                (ts(), kind, t, c, 1 if ok else 0, resp[:500]),
            )
        return ok_all

    def _send_one(self, title: str, content: str) -> tuple[bool, str]:
        if self.cfg.dry_run or not self.token:
            log.info("【未真正推送%s】%s\n%s", "（dry_run）" if self.cfg.dry_run else "（未配置 WxPusher）", title, content)
            return True, "dry_run"
        body = {
            "appToken": self.token,
            "content": content,
            "summary": title[:95],
            "contentType": 3,  # Markdown
            "uids": self.uids,
            "topicIds": self.topics,
        }
        for attempt in range(3):
            try:
                r = requests.post(WX_URL, json=body, timeout=20)
                d = r.json()
                if d.get("success") or d.get("code") == 1000:
                    return True, json.dumps(d, ensure_ascii=False)
                err = json.dumps(d, ensure_ascii=False)
            except Exception as e:  # noqa: BLE001
                err = str(e)
            log.warning("WxPusher 推送失败（第 %d 次）：%s", attempt + 1, err)
        return False, err

    # ---------- 行情行 ----------
    def price_line(self) -> str:
        q = self.db.one("SELECT * FROM quotes WHERE symbol=? ORDER BY ts DESC LIMIT 1", (self.symbol,))
        if not q or not q["last_close"]:
            return "现价：暂无"
        pct = (q["price"] / q["last_close"] - 1) * 100
        stale = "" if ts() - q["ts"] < 600 else f"（{fmt(q['ts'])}）"
        return f"现价：{q['price']:.2f}（{pct:+.2f}%）{stale}"

    def _sources_line(self, ev) -> str:
        srcs = json.loads(ev["sources"] or "[]")
        names = []
        for s in srcs:
            src, _, ch = s.partition(":")
            names.append(ch if src == "feishu" and ch else SRC.get(src, src))
        uniq = list(dict.fromkeys(names))
        txt = "、".join(uniq[:4])
        if len(srcs) > 1:
            txt += f" 等 {len(srcs)} 个来源"
        return txt

    def _links(self, ev_id: int) -> str:
        rows = self.db.q("SELECT url FROM items WHERE event_id=? AND url!='' AND url IS NOT NULL LIMIT 2", (ev_id,))
        return "".join(f"\n[原文]({r['url']})" for r in rows)

    # ---------- 单条 ----------
    def _items(self, ev_id: int, n: int = 3):
        return self.db.q(
            """SELECT * FROM items WHERE event_id=? ORDER BY
               CASE credibility WHEN 'A' THEN 0 WHEN 'B' THEN 1 WHEN 'C' THEN 2 ELSE 3 END, ts LIMIT ?""",
            (ev_id, n),
        )

    @staticmethod
    def _clean(t: str, n: int) -> str:
        import re
        t = re.sub(r"\s+", " ", (t or "")).strip()
        t = re.sub(r"（Grok 备注：.*?）", "", t)
        return t[:n] + ("…" if len(t) > n else "")

    def _get(self, row, key, default=""):
        try:
            return row[key] if row[key] is not None else default
        except (IndexError, KeyError):
            return default

    def _deep(self, ev, items) -> str:
        """红色消息：让 Kimi 写一段深度分析（背景、影响路径、要验证什么）"""
        kimi = getattr(self, "kimi", None)
        if not kimi or not kimi.available:
            return ""

        src = "\n\n".join(f"[{r['channel']}｜{fmt(r['ts'] or 0)}] {self._clean(r['text'], 900)}" for r in items)
        try:
            out = kimi.chat(
                f"你是{stock.analyst_role(self.cfg)}。只依据给出的材料，不得编造数字。\n" + stock.knowledge_card(self.cfg),
                f"事件：{ev['summary'] or ev['title']}\n\n原始材料：\n{src}\n\n"
                "请用 Markdown 写三小段，合计不超过 300 字：\n"
                "**背景**：这件事的来龙去脉（1–2 句）\n"
                f"**对{self.name}的影响路径**：通过什么环节影响业绩或估值，短期还是长期，程度多大\n"
                "**接下来要验证**：1–3 个需要跟踪的信号或时间点",
                max_tokens=1500, purpose="report", task="deep",
            )
            return out.strip()
        except Exception as e:  # noqa: BLE001
            log.warning("红色消息深度分析失败：%s", e)
            return ""

    # ---------- 单条 ----------
    def single(self, ev, update: bool = False) -> bool:
        with self._lock:
            cur = self.db.one("SELECT pushed_level, needs_update FROM events WHERE id=?", (ev["id"],))
            if cur and not update and cur["pushed_level"] in (ev["level"], "red"):
                return True  # 别的线程刚推过
            if cur and update and not cur["needs_update"]:
                return True
            return self._single(ev, update)

    def _single(self, ev, update: bool = False) -> bool:
        lv = ev["level"]
        head = "【更新】" if update else TAG.get(lv, "")
        if not update and lv == "red" and ev["pushed_level"] in ("yellow", "blue"):
            head = "【升级为红】"
        elif not update and lv == "yellow" and ev["pushed_level"] == "blue":
            head = "【升级为黄】"
        mac = bool(self._get(ev, "macro"))
        who = "大盘" if mac else self.name
        title = f"{head}{who}｜{ev['title']}"
        items = self._items(ev["id"])
        detail = self._get(ev, "detail") or (self._get(items[0], "detail") if items else "")
        body = [f"### {head}{who}｜{ev['summary'] or ev['title']}"]
        if update and ev["update_note"]:
            body.append(f"**进展**：{ev['update_note']}")
        if detail:
            body.append(f"**要点**：{detail}")
        body.append(f"**影响**：{ev['impact']}。{ev['reason'] or '—'}")
        if self._get(ev, "special") and not update:
            body.append(f"**专报**：几分钟后推送这件事的小专题专报（要点、市场反应、对{self.name}的影响）。")
        if lv == "red" and not update:
            deep = self._deep(ev, items)
            if deep:
                body.append(deep)
        if items:
            ex = self._clean(items[0]["text"], 350)
            if ex and ex not in (detail or ""):
                body.append(f"**原文摘录**（{items[0]['channel']}）：\n> {ex}")
        srcs = [f"{r['channel']}·{fmt(r['ts'] or 0, '%H:%M')}（{r['credibility'] or '?'}）" for r in self._items(ev["id"], 5)]
        body.append(f"**来源**：{'、'.join(srcs) or self._sources_line(ev)}" +
                    (f" 等 {ev['source_count']} 个" if (ev["source_count"] or 0) > 5 else ""))
        body.append(f"**{self.price_line()}**")
        content = "\n\n".join(body) + self._links(ev["id"])
        ok = self.send(title, content, "update" if update else lv)
        if ok:
            self.db.x(
                "UPDATE events SET pushed_level=?, pushed_at=?, needs_update=0, updates=COALESCE(updates,0)+? WHERE id=?",
                (lv if RANK[lv] > RANK.get(ev["pushed_level"] or "grey", 0) else ev["pushed_level"], ts(),
                 1 if update else 0, ev["id"]),
            )
        return ok

    # ---------- 打包 ----------
    def batch(self, events, label: str) -> bool:
        if not events:
            return True
        title = f"【小结 截至 {fmt(ts(), '%H:%M')}】{self.name}（{len(events)} 条）"
        lines = [f"### {title}", f"**{self.price_line()}**", ""]
        for e in sorted(events, key=lambda e: (-RANK[e["level"]], e["last_ts"])):
            lines.append(
                f"- {ICON[e['level']]} **{e['summary'] or e['title']}** — {e['impact']}｜{self._sources_line(e)}（{e['credibility']}）"
            )
            d = self._get(e, "detail")
            if d:
                lines.append(f"  {self._clean(d, 160)}")
            if e["reason"]:
                lines.append(f"  影响：{self._clean(e['reason'], 100)}")
        mood = self._mood()
        if mood:
            lines += ["", mood]
        ok = self.send(title, "\n".join(lines), f"batch_{label}")
        if ok:
            for e in events:
                self.db.x(
                    "UPDATE events SET pushed_level=?, pushed_at=? WHERE id=?",
                    (e["level"] if RANK[e["level"]] > RANK.get(e["pushed_level"] or "grey", 0) else e["pushed_level"], ts(), e["id"]),
                )
        return ok

    def _mood(self, minutes: int = 60) -> str:
        rows = self.db.q(
            """SELECT impact, COUNT(*) n FROM items WHERE ts>? AND stage='judged' AND source IN ('feishu','xueqiu','x')
               GROUP BY impact""",
            (ts() - minutes * 60,),
        )
        c = {r["impact"]: r["n"] for r in rows}
        total = sum(c.values())
        if not total:
            return ""
        bull, bear = c.get("利好", 0), c.get("利空", 0)
        mood = "偏多" if bull > bear * 1.5 else "偏空" if bear > bull * 1.5 else "中性"
        return f"群聊情绪：{mood}（近 1 小时相关消息 {total} 条，利好 {bull}／利空 {bear}）"

    # ---------- 规则调度 ----------
    def singles_last_hour(self) -> int:
        r = self.db.one(
            "SELECT COUNT(*) n FROM pushes WHERE ts>? AND kind IN ('red','yellow','update') AND ok=1", (ts() - 3600,)
        )
        return r["n"]

    def _due(self, key: str, minutes: int) -> bool:
        last = self.db.get_state(f"batch_last:{key}") or 0
        return ts() - last >= minutes * 60

    def _done(self, key: str):
        self.db.set_state(f"batch_last:{key}", ts())

    def dispatch(self, session: str):
        with self._lock:
            self._dispatch(session)

    def _fresh_ts(self, ev) -> int:
        """事件里最新一条原始消息的发布时间（判断是不是老消息用）"""
        try:  # 被判为旧闻的转发、重提不算新进展
            r = self.db.one("SELECT MAX(ts) t FROM items WHERE event_id=? AND COALESCE(old,0)=0", (ev["id"],))
        except Exception:  # noqa: BLE001
            r = self.db.one("SELECT MAX(ts) t FROM items WHERE event_id=?", (ev["id"],))
        return (r["t"] if r and r["t"] else ev["last_ts"]) or 0

    def _dispatch(self, session: str):
        """根据当前时段和推送规则，把该推的事件推出去"""
        now = ts()
        # 1. 更新类（每个事件最多一次，见 judge 里的规则）
        for ev in self.db.q("SELECT * FROM events WHERE needs_update=1 AND pushed_level IS NOT NULL"):
            if self.singles_last_hour() < self.max_singles:
                self.single(ev, update=True)

        # 2. 太旧的、被判为旧闻的事件：不再推送（会写进报告）
        self.db.x(
            """UPDATE events SET pushed_level='skipped' WHERE pushed_level IS NULL
               AND (COALESCE(stale,0)=1 OR last_ts < ?)""", (now - 12 * 3600,)
        )

        pending = self.db.q(
            """SELECT * FROM events WHERE level IN ('red','yellow','blue') AND COALESCE(stale,0)=0
               AND (pushed_level IS NULL
                    OR (level='red' AND pushed_level IN ('yellow','blue','skipped'))
                    OR (level='yellow' AND pushed_level IN ('blue','skipped')))
               AND last_ts > ? ORDER BY last_ts""",
            (now - 12 * 3600,),
        )
        overflow, yellow_batch, blue_batch = [], [], []
        for ev in pending:
            lv = ev["level"]
            mac = bool(self._get(ev, "macro"))
            age = now - self._fresh_ts(ev)
            # 原始消息超过 12 小时的不推；打包类只推最近 3 小时内的
            # （升级的事件：要有 12/3 小时内的新消息才推，老事件被转发重提不会再推）
            fast = lv == "red" or (lv == "yellow" and (session == TRADING or mac))
            if age > 12 * 3600 or (not fast and age > 3 * 3600):
                self.db.x("UPDATE events SET pushed_level='skipped' WHERE id=? AND pushed_level IS NULL", (ev["id"],))
                continue
            # 大盘级重大事件（国常会、国家队、降准降息等）：不分时段，第一时间单独推
            immediate = fast
            if immediate:
                if self.singles_last_hour() < self.max_singles:
                    self.single(ev)
                else:
                    overflow.append(ev)
            elif lv == "yellow":
                yellow_batch.append(ev)
            elif lv == "blue" and session == TRADING:
                blue_batch.append(ev)
            # 非盘中的蓝色：不单独推，写进下一份报告

        if overflow and self._due("overflow", self.overflow_min):
            if self.batch(overflow, "overflow"):
                self._done("overflow")
        if yellow_batch and self._due("yellow", self.yellow_off_min):
            if self.batch(yellow_batch, "yellow"):
                self._done("yellow")
        if blue_batch and self._due("blue", self.blue_min):
            if self.batch(blue_batch, "blue"):
                self._done("blue")

    # ---------- 异动 / 系统 / 降级 ----------
    def anomaly(self, hits: list[dict], reason: str):
        h0 = hits[0]
        title = f"【红】{self.name}｜股价异动：{h0['desc']}"
        lines = [f"### {title}"] + [f"- {h['desc']}" for h in hits[1:]] + [
            f"**可能原因**：{reason}",
            f"**现价**：{h0['price']:.2f}（{h0['day_pct']:+.2f}%）｜{fmt(h0['ts'])}",
        ]
        self.send(title, "\n\n".join(lines), "anomaly")

    def system(self, key: str, text: str, cooldown_min: int = 60):
        last = self.db.get_state(f"sysalert:{key}") or 0
        if ts() - last < cooldown_min * 60:
            return
        self.db.set_state(f"sysalert:{key}", ts())
        self.send(f"【系统】{text[:60]}", f"### 【系统】\n\n{text}", "system")


def _split(s: str, n: int) -> list[str]:
    if len(s) <= n:
        return [s]
    parts, cur = [], ""
    for line in s.split("\n"):
        if len(cur) + len(line) + 1 > n and cur:
            parts.append(cur)
            cur = ""
        cur += line + "\n"
    if cur:
        parts.append(cur)
    return parts
