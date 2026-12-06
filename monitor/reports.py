"""早报 / 午报 / 晚报 + 飞书群整理 + 雪球整理 + 重大事件专报"""
from __future__ import annotations

import json
import logging
from datetime import datetime, time, timedelta

from .collectors.funds import snapshot as funds_snapshot
from .collectors.quotes import overseas
from .llm import BudgetExceeded
from .prompts import P
from .timeutil import BJ, fmt, now_bj, ts
from . import stock

log = logging.getLogger(__name__)
RANK = {"grey": 0, "blue": 1, "yellow": 2, "red": 3}
LV_ICON = {"red": "🔴", "yellow": "🟡", "blue": "🔵"}


def _at(d, hh, mm=0) -> int:
    return int(datetime.combine(d, time(hh, mm), BJ).timestamp())


class Reporter:
    def __init__(self, ctx, pusher, health):
        self.ctx = ctx
        self.db = ctx.db
        self.cfg = ctx.cfg
        self.kimi = ctx.kimi
        self.pusher = pusher
        self.health = health
        self.name = stock.name(self.cfg)
        self.symbol = (self.cfg.get("quotes", "symbol", "") or stock.code(self.cfg))

    # ---------- 数据准备 ----------
    def events(self, start: int, end: int, tech_only: bool = False, limit: int = 40) -> list[dict]:
        rows = self.db.q(
            f"""SELECT * FROM events WHERE last_ts BETWEEN ? AND ? AND level!='grey'
                {'AND tech=1' if tech_only else ''}
                ORDER BY CASE level WHEN 'red' THEN 0 WHEN 'yellow' THEN 1 ELSE 2 END, last_ts LIMIT ?""",
            (start, end, limit),
        )
        out = []
        for r in rows:
            e = {
                "等级": LV_ICON.get(r["level"], ""), "时间": fmt(r["last_ts"]), "事件": r["summary"] or r["title"],
                "影响": r["impact"], "影响分析": r["reason"], "可信度": r["credibility"],
                "来源数": r["source_count"], "状态": r["status"],
            }
            detail = r["detail"] if "detail" in r.keys() else ""
            if detail:
                e["要点"] = detail
            if r["level"] in ("red", "yellow"):
                it = self.db.one(
                    """SELECT channel, text FROM items WHERE event_id=? ORDER BY
                       CASE credibility WHEN 'A' THEN 0 WHEN 'B' THEN 1 ELSE 2 END LIMIT 1""", (r["id"],))
                if it and it["text"]:
                    e["原文摘录"] = f"[{it['channel']}] " + " ".join(it["text"].split())[:400]
            out.append(e)
        return out

    def quote_summary(self, at: int | None = None) -> dict:
        out = {}
        syms = {self.name: self.symbol, **self.cfg.section("quotes").get("benchmarks", {})}
        for name, sym in syms.items():
            if at:
                q = self.db.one("SELECT * FROM quotes WHERE symbol=? AND ts<=? ORDER BY ts DESC LIMIT 1", (sym, at))
            else:
                q = self.db.one("SELECT * FROM quotes WHERE symbol=? ORDER BY ts DESC LIMIT 1", (sym,))
            if q and q["last_close"]:
                out[name] = {
                    "价格": round(q["price"], 3),
                    "涨跌幅%": round((q["price"] / q["last_close"] - 1) * 100, 2),
                    "成交额(亿元)": round((q["amount"] or 0) / 1e8, 2),
                    "数据时间": fmt(q["ts"]),
                }
            else:
                out[name] = "数据缺失"
        return out

    def anomalies(self, start: int, end: int) -> list[str]:
        rows = self.db.q("SELECT title, ts FROM pushes WHERE kind='anomaly' AND ts BETWEEN ? AND ?", (start, end))
        return [f"{fmt(r['ts'], '%H:%M')} {r['title']}" for r in rows]

    def counts(self, start: int, end: int) -> dict:
        rows = self.db.q(
            "SELECT source, COUNT(*) n FROM items WHERE ts BETWEEN ? AND ? GROUP BY source", (start, end)
        )
        return {r["source"]: r["n"] for r in rows}

    def mood(self, start: int, end: int) -> dict:
        rows = self.db.q(
            """SELECT impact, COUNT(*) n FROM items WHERE ts BETWEEN ? AND ? AND stage='judged'
               AND level!='grey' GROUP BY impact""", (start, end))
        return {r["impact"]: r["n"] for r in rows}

    def rumors(self) -> list[dict]:
        rows = self.db.q(
            """SELECT * FROM events WHERE credibility IN ('C','D') AND level IN ('red','yellow')
               AND last_ts>? ORDER BY last_ts DESC LIMIT 8""", (ts() - 3 * 86400,))
        return [{"传闻": r["summary"] or r["title"], "首次出现": fmt(r["first_ts"]),
                 "可信度": r["credibility"], "来源数": r["source_count"]} for r in rows]

    def calendar_today(self) -> list[str]:
        today = now_bj().strftime("%Y-%m-%d")
        evs = self.cfg.get("calendar", "events", []) or []
        out = [e.get("title", "") for e in evs if e.get("date") == today]
        d = now_bj().day
        for r in self.cfg.get("calendar", "monthly", []) or []:  # 每月固定的事，如"母公司每月初公布上月营收"
            if int(r.get("from", 1)) <= d <= int(r.get("to", 7)):
                out.append(r.get("title", ""))
        return out

    # ---------- 生成与推送 ----------
    def _write(self, template: str, data: dict, title: str, kind: str) -> str:
        date = now_bj().strftime("%Y-%m-%d")
        tpl = template.format(date=date)
        user = f"【模板】\n{tpl}\n\n【数据】\n{json.dumps(data, ensure_ascii=False, indent=1)}"
        try:
            md = self.kimi.chat(P(self.cfg).REPORT_SYSTEM, user, max_tokens=16000, purpose="report")
        except BudgetExceeded as e:
            md = self._fallback(tpl, data, str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("报告生成失败")
            md = self._fallback(tpl, data, str(e))
        md = md.strip() + "\n\n> 本报告为信息整理，不构成投资建议。"
        path = self.cfg.data_dir / "reports" / f"{date}_{kind}.md"
        path.write_text(md, encoding="utf-8")
        self.pusher.send(title, md, f"report_{kind}")
        return md

    def _fallback(self, tpl: str, data: dict, err: str) -> str:
        """AI 不可用时，直接把数据整理成文字，保证报告照常送达"""
        head = next((ln for ln in tpl.splitlines() if ln.startswith("【")), "【报告】")
        lines = [head.split("一句话")[0] + "（AI 暂不可用，以下为原始数据整理）", ""]
        for k, v in data.items():
            lines.append(f"**{k}**")
            if isinstance(v, list):
                lines += [f"- {json.dumps(x, ensure_ascii=False) if isinstance(x, dict) else x}" for x in v] or ["- 无"]
            else:
                lines.append(f"- {json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v}")
            lines.append("")
        lines.append(f"（原因：{err[:100]}）")
        return "\n".join(lines)

    def morning(self):
        now = ts()
        start = self.db.get_state("last_report_evening") or (now - 12 * 3600)
        data = {
            "隔夜外盘": overseas(self.cfg) if self.cfg.get("overseas", "enabled", True) else "未启用",
            "昨晚到今晨的重要信息": self.events(start, now, limit=15),
            "科技板块动态": self.events(start, now, tech_only=True, limit=8),
            "今日日历事件": self.calendar_today(),
            "未了结的传闻": self.rumors(),
            "系统状态": self.health.summary(),
        }
        self._write(P(self.cfg).TEMPLATE_MORNING, data, f"【早报】{self.name} {now_bj():%m-%d}", "morning")
        self.db.set_state("last_report_morning", now)

    def noon(self):
        now = ts()
        d = now_bj().date()
        start = _at(d, 9, 0)
        data = {
            "午盘行情": self.quote_summary(at=_at(d, 11, 31)),
            "上午异动": self.anomalies(start, now),
            "上午重要信息": self.events(start, now, limit=20),
            "科技板块上午动态": self.events(start, now, tech_only=True, limit=8),
            "未了结的传闻": self.rumors(),
            "系统状态": self.health.summary(),
        }
        self._write(P(self.cfg).TEMPLATE_NOON, data, f"【午报】{self.name} {now_bj():%m-%d}", "noon")

    def close(self):
        """15:30 收盘报告：收盘行情 + 盘中要点，短小精悍"""
        now = ts()
        d = now_bj().date()
        start = _at(d, 9, 0)
        data = {
            "收盘行情": self.quote_summary(at=_at(d, 15, 5)),
            "资金面（东方财富，单位亿元）": funds_snapshot(self.symbol, 5),
            "今日异动": self.anomalies(start, now),
            "今日盘中重要信息": [e for e in self.events(start, now, limit=30) if e["等级"] in ("🔴", "🟡")][:12],
            "科技板块今日动态": self.events(start, now, tech_only=True, limit=8),
            "待确认传闻": self.rumors(),
            "系统状态": self.health.summary(),
        }
        self._write(P(self.cfg).TEMPLATE_CLOSE, data, f"【收盘报告】{self.name} {now_bj():%m-%d}", "close")

    def _week_change(self, sym: str, start: int, end: int):
        first = self.db.one("SELECT last_close FROM quotes WHERE symbol=? AND ts BETWEEN ? AND ? ORDER BY ts LIMIT 1",
                            (sym, start, end))
        last = self.db.one("SELECT price FROM quotes WHERE symbol=? AND ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT 1",
                           (sym, start, end))
        if not first or not last or not first["last_close"]:
            return "数据缺失"
        return round((last["price"] / first["last_close"] - 1) * 100, 2)

    def weekly(self):
        """周日 20:00 周末摘要：一周回顾 + 周末消息 + 下周看点"""
        now = ts()
        today = now_bj().date()
        monday = today - timedelta(days=today.weekday())
        wstart = _at(monday, 0, 0)
        sat = monday + timedelta(days=5)
        syms = {self.name: self.symbol, **self.cfg.section("quotes").get("benchmarks", {})}
        daily = []
        for i in range(5):
            dd = monday + timedelta(days=i)
            if not self.ctx.cal.is_trading_day(dd):
                continue
            q = self.db.one("SELECT price,last_close FROM quotes WHERE symbol=? AND ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT 1",
                            (self.symbol, _at(dd, 9, 0), _at(dd, 15, 30)))
            top = self.events(_at(dd, 0, 0), _at(dd, 23, 59), limit=3)
            daily.append({
                "日期": f"{dd:%m-%d}",
                "涨跌幅%": round((q["price"] / q["last_close"] - 1) * 100, 2) if q and q["last_close"] else "数据缺失",
                "当天要闻": [e["事件"] for e in top],
            })
        rows = self.db.q(
            """SELECT * FROM events WHERE last_ts BETWEEN ? AND ? AND level IN ('red','yellow')
               ORDER BY CASE level WHEN 'red' THEN 0 ELSE 1 END, source_count DESC LIMIT 25""", (wstart, now))
        week_events = [{"等级": LV_ICON.get(r["level"], ""), "时间": fmt(r["last_ts"]), "事件": r["summary"] or r["title"],
                        "影响": r["impact"], "可信度": r["credibility"], "来源数": r["source_count"]} for r in rows]
        data = {
            "本周涨跌幅%": {k: self._week_change(v, wstart, now) for k, v in syms.items()},
            "本周资金面（东方财富，单位亿元）": funds_snapshot(self.symbol, 5),
            "每日简况": daily,
            "本周重要事件": week_events,
            "本周科技板块动态": self.events(wstart, now, tech_only=True, limit=12),
            "周末消息": self.events(_at(sat, 0, 0), now, limit=12),
            "传闻跟踪": self.rumors(),
            "本周采集条数": self.counts(wstart, now),
            "本周推送条数": self.db.one("SELECT COUNT(*) n FROM pushes WHERE ts>? AND ok=1", (wstart,))["n"],
            "系统状态": self.health.summary(),
        }
        self._write(P(self.cfg).TEMPLATE_WEEKLY, data, f"【周末摘要】{self.name} {now_bj():%m-%d}", "weekly")

    def evening(self):
        now = ts()
        d = now_bj().date()
        start = _at(d, 0, 0)
        prev = self.ctx.cal.prev_trading_day(d)
        audit = self.db.get_state("audit_last") or {}
        data = {
            "收盘行情": self.quote_summary(at=_at(d, 15, 5)),
            "资金面（东方财富，单位亿元）": funds_snapshot(self.symbol, 5),
            "今日异动": self.anomalies(start, now),
            "今日全部重要信息": self.events(start, now, limit=40),
            "各来源讨论条数_今日": self.counts(start, now),
            "各来源讨论条数_上一交易日": self.counts(_at(prev, 0, 0), _at(prev, 23, 59)),
            "情绪_今日": self.mood(start, now),
            "情绪_上一交易日": self.mood(_at(prev, 0, 0), _at(prev, 23, 59)),
            "科技板块今日动态": self.events(start, now, tech_only=True, limit=10),
            "待确认传闻": self.rumors(),
            "漏判复查": audit.get("missed", []) if audit.get("ts", 0) > start else [],
            "今日推送条数": self.db.one("SELECT COUNT(*) n FROM pushes WHERE ts>? AND ok=1", (start,))["n"],
            "系统状态": self.health.summary(),
            "AI额度": {"通用API近5小时已用": self.kimi.used_5h(), "设定上限": self.kimi.per_5h},
        }
        self._write(P(self.cfg).TEMPLATE_EVENING, data, f"【晚报】{self.name} {now_bj():%m-%d}", "evening")
        self.db.set_state("last_report_evening", now)

    # ---------- 飞书群整理 ----------
    # ---------- 重大事件专报 ----------
    SPECIAL_DELAY = 8 * 60      # 首次推送后等几分钟再写专报：让原文全文、各方解读、盘面反应先进来
    SPECIAL_MAX_PER_DAY = 4

    def special_due(self) -> int:
        """给标了"值得专报"的重大事件写小专题专报，返回写了几份"""
        now = ts()
        rows = self.db.q(
            """SELECT * FROM events WHERE COALESCE(special,0)=1 AND COALESCE(special_done,0)=0
               AND pushed_level IN ('red','yellow') AND pushed_at IS NOT NULL AND pushed_at < ? AND last_ts > ?
               ORDER BY pushed_at LIMIT 2""",
            (now - self.SPECIAL_DELAY, now - 6 * 3600),
        )
        done = 0
        for ev in rows:
            day = now_bj().strftime("%Y-%m-%d")
            n_today = int(self.db.get_state(f"special_count:{day}") or 0)
            if n_today >= self.SPECIAL_MAX_PER_DAY:
                break
            self.db.x("UPDATE events SET special_done=1 WHERE id=?", (ev["id"],))  # 先标记，出错也不反复写
            self.db.set_state(f"special_count:{day}", n_today + 1)
            self.special(ev)
            done += 1
        return done

    def special(self, ev) -> str:
        items = self.db.q(
            """SELECT channel, source, ts, credibility, text FROM items WHERE event_id=?
               ORDER BY CASE credibility WHEN 'A' THEN 0 WHEN 'B' THEN 1 WHEN 'C' THEN 2 ELSE 3 END, ts LIMIT 12""",
            (ev["id"],),
        )
        now = ts()
        data = {
            "事件": {
                "标题": ev["title"], "等级": LV_ICON.get(ev["level"], ""), "可信度": ev["credibility"],
                "首次出现": fmt(ev["first_ts"] or now), "要点": ev["detail"] if "detail" in ev.keys() else "",
                "影响分析": ev["reason"], "来源数": ev["source_count"],
            },
            "相关消息原文": [
                f"[{r['channel']}·{fmt(r['ts'] or now, '%H:%M')}·{r['credibility'] or '?'}] " + " ".join((r["text"] or "").split())[:700]
                for r in items
            ],
            "最新行情": self.quote_summary(),
            "股价异动": self.anomalies(now - 6 * 3600, now),
            "同时段其他重要事件": [e for e in self.events(now - 4 * 3600, now, limit=15) if e["事件"] != (ev["summary"] or ev["title"])][:10],
        }
        title = f"【专报】{ev['title']}"
        tpl = P(self.cfg).TEMPLATE_SPECIAL.format(date=now_bj().strftime("%Y-%m-%d"))
        user = f"【模板】\n{tpl}\n\n【数据】\n{json.dumps(data, ensure_ascii=False, indent=1)}"
        try:
            md = self.kimi.chat(P(self.cfg).REPORT_SYSTEM, user, max_tokens=8000, purpose="report")
        except Exception as e:  # noqa: BLE001
            log.warning("专报生成失败：%s", e)
            md = self._fallback(tpl, data, str(e))
        md = md.strip() + "\n\n> 本专报为信息整理，不构成投资建议。"
        path = self.cfg.data_dir / "reports" / f"{now_bj():%Y-%m-%d_%H%M}_special_{ev['id']}.md"
        path.write_text(md, encoding="utf-8")
        self.pusher.send(title, md, "report_special")
        return md

    def feishu_digest(self, label: str):
        now = ts()
        key = f"last_digest_feishu"
        start = self.db.get_state(key) or (now - 12 * 3600)
        chats = self.cfg.get("feishu", "chats", [])
        if not chats or not self.cfg.get("feishu", "enabled", False):
            return  # 没接飞书群就不推空的整理
        parts = [f"### 【飞书群整理·{label}】{fmt(start)} – {fmt(now)}"]
        for chat in chats:
            rows = self.db.q(
                "SELECT * FROM items WHERE source='feishu' AND channel=? AND ts BETWEEN ? AND ? ORDER BY ts",
                (chat.get("name", chat["id"]), start, now),
            )
            if not rows:
                parts.append(f"\n#### {chat.get('name')}\n无新消息")
                continue
            lines = self._select_lines(rows, 50000)
            try:
                md = self.kimi.chat(
                    P(self.cfg).FEISHU_DIGEST_SYSTEM,
                    f"群名：{chat.get('name')}，时间段：{fmt(start)}–{fmt(now)}，共 {len(rows)} 条消息。"
                    f"请整理成不超过 1000 字的要点，按主题分小标题。\n\n" + "\n".join(lines),
                    max_tokens=5000, purpose="report",
                )
            except BudgetExceeded:
                md = "（AI 额度不足，本群未整理；高等级信息已在实时推送和报告中体现）"
            except Exception as e:  # noqa: BLE001
                md = f"（整理失败：{str(e)[:80]}）"
            parts.append(f"\n#### {chat.get('name')}（{len(rows)} 条）\n{md.strip()}")
        content = "\n".join(parts)
        (self.cfg.data_dir / "reports" / f"{now_bj():%Y-%m-%d}_feishu_{label}.md").write_text(content, encoding="utf-8")
        self.pusher.send(f"【飞书群整理·{label}】{now_bj():%m-%d}", content, "report_feishu")
        self.db.set_state(key, now)

    @staticmethod
    def _select_lines(rows, max_chars: int) -> list[str]:
        def line(r):
            t = (r["text"] or "").replace("\n", " ")
            return f"{fmt(r['ts'], '%H:%M')} {r['author'] or '?'}：{t[:400]}"
        lines = [line(r) for r in rows]
        if sum(len(x) for x in lines) <= max_chars:
            return lines
        # 太多时优先保留：命中关键词、带附件、较长的消息
        scored = sorted(
            rows,
            key=lambda r: (r["priority"], 1 if r["attachments"] and r["attachments"] != "[]" else 0,
                           len(r["text"] or "")),
            reverse=True,
        )
        keep, total = set(), 0
        for r in scored:
            ln = len(line(r))
            if total + ln > max_chars:
                break
            keep.add(r["id"])
            total += ln
        return [line(r) for r in rows if r["id"] in keep]

    # ---------- 雪球整理 ----------
    def xueqiu_digest(self, label: str):
        now = ts()
        key = "last_digest_xueqiu"
        start = self.db.get_state(key) or (now - 12 * 3600)
        rows = self.db.q("SELECT * FROM items WHERE source='xueqiu' AND ts BETWEEN ? AND ?", (start, now))
        if not rows:
            content = f"### 【雪球整理·{label}】\n\n这段时间没有采集到新帖子。"
        else:
            def score(r):
                m = json.loads(r["meta"] or "{}")
                return m.get("reply", 0) * 2 + m.get("like", 0) + m.get("retweet", 0) * 3 + \
                    (50 if r["level"] in ("red", "yellow") else 0)
            top = sorted(rows, key=score, reverse=True)[:60]
            posts = []
            for r in top:
                m = json.loads(r["meta"] or "{}")
                posts.append(f"[{r['author']}｜粉丝{m.get('followers', 0)}｜回复{m.get('reply', 0)} 赞{m.get('like', 0)}"
                             f"｜{fmt(r['ts'])}] {(r['text'] or '')[:600]} {r['url'] or ''}")
            try:
                md = self.kimi.chat(
                    P(self.cfg).XUEQIU_DIGEST_SYSTEM,
                    f"时间段：{fmt(start)}–{fmt(now)}，共采集 {len(rows)} 帖，以下是互动最高的 {len(top)} 帖：\n\n"
                    + "\n\n".join(posts),
                    max_tokens=3000, purpose="report",
                )
            except Exception as e:  # noqa: BLE001
                md = f"（AI 暂不可用：{str(e)[:60]}）\n\n" + "\n".join(f"- {p[:150]}" for p in posts[:10])
            content = f"### 【雪球整理·{label}】{fmt(start)} – {fmt(now)}（共 {len(rows)} 帖）\n\n{md.strip()}"
        (self.cfg.data_dir / "reports" / f"{now_bj():%Y-%m-%d}_xueqiu_{label}.md").write_text(content, encoding="utf-8")
        self.pusher.send(f"【雪球整理·{label}】{now_bj():%m-%d}", content, "report_xueqiu")
        self.db.set_state(key, now)
