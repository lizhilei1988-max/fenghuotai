"""本地 SQLite 数据库：所有信息留底、去重、可追溯"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from .timeutil import ts

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,          -- feishu / xueqiu / x / announcement / sse_qa / anomaly
    source_id TEXT NOT NULL,
    channel TEXT,                  -- 飞书群名 / 雪球 / X 话题
    author TEXT,
    ts INTEGER,                    -- 原始发布时间
    text TEXT,                     -- 文字（含图片识别文字、PDF 摘录）
    url TEXT,
    attachments TEXT,              -- JSON: [{type, path, ocr}]
    meta TEXT,                     -- JSON: 点赞数、回复数等
    kw_labels TEXT,                -- 命中词表的圈层
    kw_hits TEXT,
    priority INTEGER DEFAULT 0,
    tech INTEGER DEFAULT 0,
    stage TEXT DEFAULT 'new',      -- new / judged / skipped
    level TEXT,                    -- red / yellow / blue / grey
    credibility TEXT,              -- A / B / C / D
    impact TEXT,                   -- 利好 / 利空 / 中性
    summary TEXT,
    reason TEXT,
    event_id INTEGER,
    audited INTEGER DEFAULT 0,
    created_at INTEGER,
    UNIQUE(source, source_id)
);
CREATE INDEX IF NOT EXISTS idx_items_ts ON items(ts);
CREATE INDEX IF NOT EXISTS idx_items_stage ON items(stage);
CREATE INDEX IF NOT EXISTS idx_items_event ON items(event_id);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT,
    summary TEXT,
    level TEXT,
    impact TEXT,
    credibility TEXT,
    reason TEXT,
    tech INTEGER DEFAULT 0,
    first_ts INTEGER,
    last_ts INTEGER,
    sources TEXT,                  -- JSON 列表：出现过的来源
    source_count INTEGER DEFAULT 1,
    pushed_level TEXT,             -- 已推送过的最高等级
    pushed_at INTEGER,
    needs_update INTEGER DEFAULT 0,
    update_note TEXT,
    status TEXT DEFAULT 'open'     -- open / confirmed / denied
);
CREATE INDEX IF NOT EXISTS idx_events_last ON events(last_ts);

CREATE TABLE IF NOT EXISTS quotes (
    ts INTEGER,
    symbol TEXT,
    price REAL,
    last_close REAL,
    vol REAL,                      -- 当日累计成交量
    amount REAL,                   -- 当日累计成交额
    PRIMARY KEY(ts, symbol)
);

CREATE TABLE IF NOT EXISTS pushes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER,
    kind TEXT,                     -- red / yellow / batch / report / system / update / anomaly
    title TEXT,
    content TEXT,
    ok INTEGER,
    resp TEXT
);
CREATE INDEX IF NOT EXISTS idx_pushes_ts ON pushes(ts);

CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS health (
    source TEXT PRIMARY KEY,
    last_ok INTEGER,
    last_new INTEGER,
    last_error TEXT,
    last_error_ts INTEGER,
    consecutive_errors INTEGER DEFAULT 0,
    today_count INTEGER DEFAULT 0,
    today_date TEXT
);

CREATE TABLE IF NOT EXISTS usage (
    day TEXT,
    kind TEXT,                     -- kimi / vision / grok
    n INTEGER DEFAULT 0,
    PRIMARY KEY(day, kind)
);
"""


class DB:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---------- 通用 ----------
    def q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, args: tuple = ()):
        with self._lock:
            return self.conn.execute(sql, args).fetchone()

    def x(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    # ---------- state ----------
    def get_state(self, key: str, default=None):
        r = self.one("SELECT value FROM state WHERE key=?", (key,))
        if r is None:
            return default
        try:
            return json.loads(r["value"])
        except json.JSONDecodeError:
            return r["value"]

    def set_state(self, key: str, value):
        self.x(
            "INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    # ---------- items ----------
    def add_item(self, item: dict) -> int | None:
        """插入一条信息，重复则返回 None"""
        cols = [
            "source", "source_id", "channel", "author", "ts", "text", "url",
            "attachments", "meta", "kw_labels", "kw_hits", "priority", "tech", "stage",
        ]
        vals = []
        for c in cols:
            v = item.get(c)
            if c == "stage" and not v:
                v = "new"
            if c in ("attachments", "meta") and v is not None and not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False)
            if c in ("kw_labels", "kw_hits") and isinstance(v, list):
                v = ",".join(v)
            vals.append(v)
        with self._lock:
            try:
                cur = self.conn.execute(
                    f"INSERT INTO items({','.join(cols)},created_at) VALUES({','.join('?' * len(cols))},?)",
                    (*vals, ts()),
                )
                self.conn.commit()
                return cur.lastrowid
            except sqlite3.IntegrityError:
                return None

    # ---------- 一次性修正历史数据 ----------
    def migrate(self) -> list[str]:
        """每项修正只执行一次（记在 state 表里），返回本次做了什么，写进日志"""
        from .timeutil import local_shift_to_real

        done = []
        if not self.get_state("migr:feishu_tz_v1"):
            # 飞书消息时间以前按北京时间理解了本机时间，比真实时间早 16 小时：加回去
            now = ts()
            n = 0
            for r in self.q(
                """SELECT id, ts, created_at FROM items WHERE source='feishu' AND ts IS NOT NULL
                   AND created_at IS NOT NULL AND created_at - ts > 6*3600"""
            ):
                shift = local_shift_to_real(r["ts"])
                if shift > 0 and r["ts"] + shift <= r["created_at"] + 600:
                    self.x("UPDATE items SET ts=ts+? WHERE id=?", (shift, r["id"]))
                    n += 1
            for r in self.q("SELECT key, value FROM state WHERE key LIKE 'feishu_cursor:%'"):
                try:
                    v = int(json.loads(r["value"]))
                except (TypeError, ValueError):
                    continue
                self.set_state(r["key"], min(v + local_shift_to_real(v), now - 60))
            # 含飞书消息的事件，按修正后的消息时间重算首次、最近出现时间
            self.x(
                """UPDATE events SET
                     first_ts = COALESCE((SELECT MIN(ts) FROM items i WHERE i.event_id=events.id AND i.ts IS NOT NULL), first_ts),
                     last_ts  = COALESCE((SELECT MAX(ts) FROM items i WHERE i.event_id=events.id AND i.ts IS NOT NULL), last_ts)
                   WHERE id IN (SELECT DISTINCT event_id FROM items WHERE source='feishu' AND event_id IS NOT NULL)"""
            )
            self.set_state("migr:feishu_tz_v1", now)
            done.append(f"飞书消息时间修正 {n} 条")
        if not self.get_state("migr:announce_backfill_v1"):
            # 第一次抓公告时，发布时间没解析出来的旧公告被当成了新消息：只存档；
            # 完全由这些旧公告构成的事件降为灰色，不再进报告
            self.x("UPDATE items SET stage='skipped' WHERE source='announcement' AND ts IS NULL AND stage='new'")
            bad = "SELECT event_id FROM items WHERE source='announcement' AND ts IS NULL AND event_id IS NOT NULL"
            good = ("SELECT event_id FROM items WHERE event_id IS NOT NULL "
                    "AND NOT (source='announcement' AND ts IS NULL)")
            n = self.one(f"SELECT COUNT(*) n FROM events WHERE id IN ({bad}) AND id NOT IN ({good})")["n"]
            self.x(
                f"""UPDATE events SET level='grey', needs_update=0,
                      update_note='旧公告：第一次抓取时被误当成新消息（已更正）'
                    WHERE id IN ({bad}) AND id NOT IN ({good})"""
            )
            self.set_state("migr:announce_backfill_v1", ts())
            done.append(f"旧公告误报事件降级 {n} 个")
        return done

    # ---------- health ----------
    def health_ok(self, source: str, new_count: int = 0):
        from .timeutil import now_bj
        today = now_bj().strftime("%Y-%m-%d")
        now = ts()
        r = self.one("SELECT today_date, today_count FROM health WHERE source=?", (source,))
        cnt = new_count
        if r and r["today_date"] == today:
            cnt += r["today_count"] or 0
        self.x(
            """INSERT INTO health(source,last_ok,last_new,consecutive_errors,today_count,today_date)
               VALUES(?,?,?,0,?,?)
               ON CONFLICT(source) DO UPDATE SET last_ok=excluded.last_ok,
                 last_new=CASE WHEN ?>0 THEN excluded.last_ok ELSE health.last_new END,
                 consecutive_errors=0, today_count=excluded.today_count, today_date=excluded.today_date""",
            (source, now, now if new_count else None, cnt, today, new_count),
        )

    def health_err(self, source: str, err: str):
        self.x(
            """INSERT INTO health(source,last_error,last_error_ts,consecutive_errors)
               VALUES(?,?,?,1)
               ON CONFLICT(source) DO UPDATE SET last_error=excluded.last_error,
                 last_error_ts=excluded.last_error_ts,
                 consecutive_errors=health.consecutive_errors+1""",
            (source, err[:500], ts()),
        )

    # ---------- usage ----------
    def bump_usage(self, kind: str, n: int = 1) -> int:
        from .timeutil import now_bj
        day = now_bj().strftime("%Y-%m-%d")
        self.x(
            "INSERT INTO usage(day,kind,n) VALUES(?,?,?) ON CONFLICT(day,kind) DO UPDATE SET n=n+?",
            (day, kind, n, n),
        )
        return self.usage(kind)

    def usage(self, kind: str) -> int:
        from .timeutil import now_bj
        day = now_bj().strftime("%Y-%m-%d")
        r = self.one("SELECT n FROM usage WHERE day=? AND kind=?", (day, kind))
        return r["n"] if r else 0
