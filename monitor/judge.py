"""AI 判断：打包交给 AI 分级、归并事件、多源升级、漏判抽查"""
from __future__ import annotations

import json
import logging
import random
import re

from . import blocklist, macro
from .llm import BudgetExceeded, ContentFiltered
from .prompts import P
from .timeutil import fmt, ts

log = logging.getLogger(__name__)

RANK = {"grey": 0, "blue": 1, "yellow": 2, "red": 3}
CRED = {"A": 4, "B": 3, "C": 2, "D": 1}
SRC_NAME = {"sec": "SEC公告", 
    "feishu": "飞书", "xueqiu": "雪球", "x": "X", "tech_news": "科技新闻",
    "announcement": "公告", "sse_qa": "e互动", "anomaly": "行情异动",
}


def item_line(r, limit: int = 600) -> dict:
    text = (r["text"] or "").replace("\r", "")
    lim = 1500 if r["priority"] else limit
    return {
        "id": r["id"],
        "来源": f"{SRC_NAME.get(r['source'], r['source'])}·{r['channel'] or ''}",
        "作者": r["author"] or "",
        "时间": fmt(r["ts"] or r["created_at"]),
        "命中词": r["kw_hits"] or "",
        "内容": text[:lim],
    }


class Judge:
    def __init__(self, ctx):
        self.ctx = ctx
        self.db = ctx.db
        self.kimi = ctx.kimi
        for tbl in ("items", "events"):  # 新增"关键事实"字段（老数据库自动升级）
            try:
                self.db.x(f"ALTER TABLE {tbl} ADD COLUMN detail TEXT")
            except Exception:  # noqa: BLE001
                pass
        for col in ("stale INTEGER DEFAULT 0", "updates INTEGER DEFAULT 0",  # 旧闻标记、更新次数
                    "macro INTEGER DEFAULT 0", "special INTEGER DEFAULT 0", "special_done INTEGER DEFAULT 0"):
            try:
                self.db.x(f"ALTER TABLE events ADD COLUMN {col}")
            except Exception:  # noqa: BLE001
                pass
        try:  # 单条消息的旧闻标记（旧闻不算事件的"新进展"）
            self.db.x("ALTER TABLE items ADD COLUMN old INTEGER DEFAULT 0")
        except Exception:  # noqa: BLE001
            pass
        self._last_new = False

        # 一次性清理：11-26 那段"内容审核拒绝→每分钟重发"的失败调用不再占本系统的 5 小时用量计数
        if not self.db.get_state("cleanup_cf_loop_20261126"):
            try:
                self.db.x("DELETE FROM calls WHERE ts BETWEEN 1795694640 AND 1795746120")
            except Exception:  # noqa: BLE001
                pass
            self.db.set_state("cleanup_cf_loop_20261126", 1)

    # ---------- 主流程 ----------
    PER_ITEM = 450  # 每条结果大约要多少 token 的正文

    def batch_cap(self) -> int:
        """一次最多打包多少条：保证"思考余量 + 每条正文"放得进模型的输出上限"""
        room = getattr(self.kimi, "max_output", 32000) - getattr(self.kimi, "headroom", 0) - 600
        return max(1, room // self.PER_ITEM)

    def run(self, max_batches: int = 6) -> int:
        """处理待判断消息，返回处理条数"""
        self._purge_blocked()
        base = int(self.ctx.cfg.get("kimi", "batch_size", 40))
        done = 0
        for _ in range(max_batches):
            size = min(int(base * (1 + 2 * self.kimi.pressure())), self.batch_cap())  # 额度越紧，单次打包越多
            fails = int(self.db.get_state("judge_fail_streak") or 0)
            if fails:
                size = max(1, size >> min(fails, 6))  # 连续出错时减半打包，把出问题的消息隔离出来
            rows = self.db.q(
                # 新消息优先（积压时先判最近的，老消息随后补上），同一批内按时间先后处理
                "SELECT * FROM items WHERE stage='new' ORDER BY priority DESC, ts DESC LIMIT ?", (size,)
            )
            if not rows:
                break
            rows = sorted(rows, key=lambda r: r["ts"] or 0)
            try:
                n, complete = self._judge(rows)
            except BudgetExceeded as e:
                log.warning("Kimi 额度暂时不足：%s", e)
                self.ctx.db.set_state("kimi_budget_blocked_since", self.ctx.db.get_state("kimi_budget_blocked_since") or ts())
                self.ctx.db.set_state("kimi_budget_reason", str(e)[:120])
                break
            except ValueError as e:
                # 模型输出无法解析：这批消息保持"待判断"，下一轮减半重试；单条连续 3 次都不行才跳过
                fails += 1
                self.db.set_state("judge_fail_streak", fails)
                if len(rows) == 1:
                    self._miss(rows[0]["id"])
                if done:
                    log.warning("AI 判断：本批 %d 条输出无法解析，下一轮减半重试：%s", len(rows), e)
                    break
                raise ValueError(f"{e}（连续第 {fails} 次；这 {len(rows)} 条保留，下一轮减半重试）") from None
            self.ctx.db.set_state("kimi_budget_blocked_since", None)
            self.db.set_state("judge_fail_streak", (fails + 1) if not complete else None)
            done += n
            if not complete or len(rows) < size:
                break
        return done

    def _purge_blocked(self):
        """库里还没判断的 X/科技新闻消息，如命中屏蔽规则，直接剔除（不交给 Kimi）"""
        rows = self.db.q(
            "SELECT id,source,author,text,url FROM items WHERE stage='new' AND source IN (%s)"
            % ",".join("?" * len(blocklist.SOURCES)), blocklist.SOURCES,
        )
        for r in rows:
            why = blocklist.check(self.ctx.cfg, self.db, dict(r))
            if why:
                self.db.x("UPDATE items SET stage='skipped', reason=? WHERE id=?", (f"屏蔽：{why}"[:200], r["id"]))
                log.info("剔除 X 宣传内容 %s（%s）", r["id"], why)

    def _judge(self, rows, events: bool = True) -> tuple[int, bool]:
        """判断并写回一批消息，返回 (处理条数, 输出是否完整)。
        Kimi 内容审核拒绝整批时：对半拆开分别判，把触发审核的那条找出来单独跳过，
        其余消息照常判断（以前会整批每分钟重发，白白耗光额度）。"""
        try:
            results, complete = self._call(rows, events)
        except ContentFiltered as e:
            if len(rows) > 1:
                mid = len(rows) // 2
                log.warning("%s：本批 %d 条拆成两半分别判断，找出问题消息", e, len(rows))
                n1, c1 = self._judge(rows[:mid], events)
                n2, c2 = self._judge(rows[mid:], events)
                return n1 + n2, c1 and c2
            if events:  # 单条也被拒：先排除"近期已知事件"列表的影响
                return self._judge(rows, events=False)
            r = rows[0]
            self.db.x(
                "UPDATE items SET stage='judged', level='grey', reason=? WHERE id=? AND stage='new'",
                ("Kimi 内容审核拒绝判断，已跳过", r["id"]),
            )
            log.warning("消息 %s（%s·%s）触发 Kimi 内容审核，已跳过：%s", r["id"], r["source"], r["channel"] or "",
                        (r["text"] or "")[:60].replace("\n", " "))
            return 1, True
        self._apply(rows, results, complete)
        return (len(rows) if complete else sum(1 for r in rows if r["id"] in results)), complete

    def _miss(self, item_id: int) -> int:
        """记一次"没判出来"；连续 3 次则跳过这条，避免一直卡住"""
        miss = (self.db.get_state(f"miss:{item_id}") or 0) + 1
        self.db.set_state(f"miss:{item_id}", miss)
        if miss >= 3:
            self.db.x("UPDATE items SET stage='skipped' WHERE id=? AND stage='new'", (item_id,))
            log.warning("消息 %s 连续 %d 次没能判断，已跳过", item_id, miss)
        return miss

    def _recent_events(self) -> list[dict]:
        rows = self.db.q(
            "SELECT id,title,level,first_ts FROM events WHERE last_ts>? AND level!='grey' ORDER BY last_ts DESC LIMIT 80",
            (ts() - 3 * 86400,),
        )
        return [{"编号": r["id"], "标题": r["title"], "等级": r["level"], "首次出现": fmt(r["first_ts"] or 0)} for r in rows]

    def _call(self, rows, events: bool = True) -> tuple[dict[int, dict], bool]:
        """返回 (按 id 的结果, 输出是否完整)"""
        payload = {
            "近期已知事件": self._recent_events() if events else [],
            "待判断消息": [item_line(r) for r in rows],
        }
        user = "请逐条判断以下消息：\n" + json.dumps(payload, ensure_ascii=False)
        # 正文预算按条数算；思考余量由 Kimi 客户端统一加上
        data = self.kimi.chat_json(P(self.ctx.cfg).JUDGE_SYSTEM, user, max_tokens=600 + self.PER_ITEM * len(rows),
                                   partial_key="results")
        complete = not (isinstance(data, dict) and data.get("_partial"))
        if isinstance(data, dict):
            res = data.get("results") or []
        elif isinstance(data, list):
            res = data
        else:
            res = []
        out = {}
        for r in res:
            if not isinstance(r, dict):
                continue
            try:
                out[int(r.get("id"))] = r
            except (TypeError, ValueError):
                continue
        return out, complete

    # ---------- 写回结果、归并事件 ----------
    def _apply(self, rows, results: dict[int, dict], complete: bool = True):
        trusted_handles = {h.lower().lstrip("@") for h in self.ctx.cfg.get("x", "trusted_handles", [])}
        for r in rows:
            res = results.get(r["id"])
            if not res:
                # 模型漏了这条：保持 new，下次再判；连续漏判 3 次则跳过
                # 输出被截断时没写到的不算漏判（是上限不够，不是消息有问题）
                if complete:
                    self._miss(r["id"])
                continue
            level = res.get("level") if res.get("level") in RANK else "grey"
            cred = res.get("credibility") if res.get("credibility") in CRED else "D"
            meta = json.loads(r["meta"] or "{}")
            if meta.get("credibility") == "A" or r["source"] in ("announcement", "sse_qa", "sec"):
                cred = "A"
            elif meta.get("trusted") or (r["author"] or "").lower().lstrip("@") in trusted_handles:
                if CRED[cred] < CRED["C"]:
                    cred = "C"
            impact = res.get("impact") if res.get("impact") in ("利好", "利空", "中性") else "中性"
            summary = (res.get("summary") or "")[:80]
            reason = (res.get("reason") or "")[:240]
            detail = (res.get("detail") or "")[:400]
            tech = 1 if res.get("tech") or r["tech"] else 0
            old = bool(res.get("old_news"))
            # 大盘级重大事件：命中关键词且来源可靠，至少标黄（不能因"和这只股票无直接关系"被降为蓝色）
            kw_macro = bool(macro.floor_hits(r["text"] or ""))
            is_macro = bool(res.get("macro")) or (kw_macro and CRED[cred] >= CRED["B"])
            if is_macro and kw_macro and CRED[cred] >= CRED["B"] and not old and RANK[level] < RANK["yellow"]:
                level = "yellow"
                reason = reason or "大盘级重大政策/事件，影响整体市场风险偏好"
            if level == "red" and not reason:
                level = "yellow"  # 答不出原因不得标红
            if old and level in ("red", "yellow"):
                level = "blue"  # 旧闻：降为蓝色，不再即时推送，写进报告
            special = bool(res.get("special")) and level == "red" and CRED[cred] >= CRED["B"] and not old
            event_id = None
            if level != "grey":
                event_id = self._event(r, res, level, cred, impact, summary, reason, tech, detail)
                if event_id:
                    self.db.x("UPDATE events SET macro=MAX(COALESCE(macro,0),?), special=MAX(COALESCE(special,0),?) WHERE id=?",
                              (1 if is_macro and level in ("red", "yellow") else 0, 1 if special else 0, event_id))
                # 旧闻只在"这条消息新建了事件"时才把事件标为旧闻；
                # 归并到当天已有事件的转发、汇总不能把整件事拖成旧闻（11-27 国常会就是这样漏推的）
                if old and event_id and self._last_new:
                    self.db.x("UPDATE events SET stale=1 WHERE id=? AND pushed_level IS NULL", (event_id,))
            self.db.x(
                """UPDATE items SET stage='judged', level=?, credibility=?, impact=?, summary=?, reason=?,
                   event_id=?, tech=?, detail=?, old=? WHERE id=?""",
                (level, cred, impact, summary, reason, event_id, tech, detail, 1 if old else 0, r["id"]),
            )

    def _event(self, r, res, level, cred, impact, summary, reason, tech, detail="") -> int:
        src = f"{r['source']}:{r['channel'] or ''}"
        ref = res.get("event_ref")
        ev = None
        if ref:
            try:
                ev = self.db.one("SELECT * FROM events WHERE id=?", (int(ref),))
            except (TypeError, ValueError):
                ev = None
        t = r["ts"] or ts()
        if ev is None:
            # 同一批里讲同一件事的消息：按标题相似度归并到 24 小时内的已有事件
            ev = self._similar_event(res.get("event_title") or summary)
        self._last_new = ev is None
        if ev is None:
            title = (res.get("event_title") or summary)[:40]
            return self.db.x(
                """INSERT INTO events(title,summary,level,impact,credibility,reason,tech,first_ts,last_ts,sources,source_count,detail)
                   VALUES(?,?,?,?,?,?,?,?,?,?,1,?)""",
                (title, summary, level, impact, cred, reason, tech, t, t, json.dumps([src], ensure_ascii=False), detail),
            )
        sources = set(json.loads(ev["sources"] or "[]"))
        sources.add(src)
        new_level = level if RANK[level] > RANK[ev["level"]] else ev["level"]
        new_cred = cred if CRED[cred] > CRED.get(ev["credibility"] or "D", 1) else ev["credibility"]
        note = None
        # 多源传播升级：C/D 级传闻 30 分钟内出现在 3 个以上独立来源 → 至少黄色
        if len(sources) >= 3 and RANK[new_level] < RANK["yellow"] and (t - ev["first_ts"]) <= 1800 \
                and CRED.get(new_cred, 1) <= CRED["C"]:
            new_level = "yellow"
            note = "多源传播，待官方确认"
        # 已推送过的事件，有了更可靠的来源或升级 → 推"更新"
        # 规则收紧：每个事件最多推一次更新；只有"传闻被官方或主流媒体证实"才推；
        # 首次推送后 30 分钟内的补充信息不再单独推（避免看起来像重复）
        needs_update = ev["needs_update"]
        pushed = ev["pushed_level"] not in (None, "skipped")
        try:
            n_upd = ev["updates"] or 0
        except (IndexError, KeyError):
            n_upd = 0
        if pushed and n_upd == 0 and not needs_update and (ts() - (ev["pushed_at"] or 0)) > 1800:
            was_rumor = CRED.get(ev["credibility"] or "D", 1) <= CRED["C"]
            if was_rumor and CRED.get(new_cred, 1) >= CRED["B"]:
                needs_update, note = 1, f"传闻获得{new_cred}级来源证实：{summary}"
        self.db.x(
            """UPDATE events SET level=?, credibility=?, last_ts=?, sources=?, source_count=?,
               summary=CASE WHEN ? > ? THEN ? ELSE summary END,
               reason=CASE WHEN ? > ? THEN ? ELSE reason END,
               impact=CASE WHEN ? > ? THEN ? ELSE impact END,
               detail=CASE WHEN ? > ? OR COALESCE(detail,'')='' THEN ? ELSE detail END,
               tech=MAX(tech, ?), needs_update=?, update_note=COALESCE(?, update_note) WHERE id=?""",
            (
                new_level, new_cred, max(t, ev["last_ts"] or t), json.dumps(sorted(sources), ensure_ascii=False),
                len(sources),
                CRED[cred], CRED.get(ev["credibility"] or "D", 1), summary,
                CRED[cred], CRED.get(ev["credibility"] or "D", 1), reason,
                CRED[cred], CRED.get(ev["credibility"] or "D", 1), impact,
                CRED[cred], CRED.get(ev["credibility"] or "D", 1), detail,
                tech, needs_update, note, ev["id"],
            ),
        )
        return ev["id"]

    def _similar_event(self, title: str):
        from difflib import SequenceMatcher

        if not title:
            return None
        norm = lambda s: re.sub(r"[\s，。,.！!？?：:“”\"'、（）()【】\[\]传闻消息称据]", "", s or "")  # noqa: E731
        t = norm(title)
        if len(t) < 4:
            return None
        best, score = None, 0.0
        for e in self.db.q("SELECT * FROM events WHERE last_ts>? ORDER BY last_ts DESC LIMIT 300", (ts() - 3 * 86400,)):
            for cand in (e["title"], e["summary"]):
                sc = SequenceMatcher(None, t, norm(cand)).ratio()
                if sc > score:
                    best, score = e, sc
        return best if score >= 0.6 else None

    # ---------- 漏判抽查 ----------
    def audit(self) -> list[dict]:
        n = int(self.ctx.cfg.get("kimi", "audit_sample_per_day", 60))
        rows = self.db.q(
            "SELECT * FROM items WHERE stage='judged' AND level='grey' AND audited=0 AND ts>? ",
            (ts() - 86400,),
        )
        if not rows:
            return []
        sample = random.sample(list(rows), min(n, len(rows)))
        try:
            data = self.kimi.chat_json(
                P(self.ctx.cfg).AUDIT_SYSTEM, json.dumps([item_line(r, 300) for r in sample], ensure_ascii=False)
            )
        except BudgetExceeded:
            return []
        self.db.x(
            f"UPDATE items SET audited=1 WHERE id IN ({','.join(str(r['id']) for r in sample)})"
        )
        missed = data.get("missed", []) if isinstance(data, dict) else []
        out = []
        for m in missed:
            try:
                iid = int(m.get("id"))
            except (TypeError, ValueError):
                continue
            self.db.x("UPDATE items SET level='blue', reason=? WHERE id=?", (f"复查补判：{m.get('why', '')}", iid))
            out.append(m)
        self.db.set_state("audit_last", {"ts": ts(), "checked": len(sample), "missed": out})
        return out
