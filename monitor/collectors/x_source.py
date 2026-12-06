"""X 与科技新闻：三种接法，在 config.toml 的 [x] mode 里选
- "api"：用你自己的 xAI API key，程序直接调 x_search 搜关键词；填了 accounts 还会单独看你关注的账号
- "inbox"：收件箱。Grok Bot 或任何能定时搜索的 AI 助手，把结果按固定格式写成 JSON 文件放进 inbox 文件夹，程序去读
           （例行任务模板：python3 run.py x-routine 会按你的关键词和文件夹生成）
- "off"：不接 X（默认）
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timedelta, timezone

from .. import stock
from ..llm import XAI, parse_json
from ..timeutil import parse_time, ts
from .base import Collector

INBOX_FORMAT = """{
  "generated_at": "2026-11-23T10:30:00+08:00",
  "kind": "x",
  "items": [
    {"id": "帖子ID或链接", "url": "https://x.com/...", "author": "@handle",
     "time": "2026-11-23T10:12:00+08:00", "text": "帖子原文（中文翻译放在后面）", "why": "为什么相关"}
  ]
}"""


class XInboxCollector(Collector):
    name = "x"

    def enabled(self) -> bool:
        return self.ctx.cfg.get("x", "mode", "off") == "inbox"

    def run(self) -> int:
        inbox = self.ctx.cfg.x_inbox
        new = 0
        files = sorted(p for p in inbox.iterdir() if p.is_file() and p.suffix.lower() in (".json", ".txt", ".md"))
        for f in files:
            # 跳过还在写入中的文件（30 秒内修改过）
            if f.stat().st_mtime > ts() - 30:
                continue
            try:
                raw = f.read_text(encoding="utf-8", errors="ignore")
                data = parse_json(raw)
                if isinstance(data, list):
                    data = {"items": data}
                kind = data.get("kind", "x")
                for it in data.get("items", []):
                    text = (it.get("text") or "").strip()
                    if not text:
                        continue
                    if it.get("why"):
                        text += f"\n（Grok 备注：{it['why']}）"
                    sid = str(it.get("id") or it.get("url") or hashlib.md5(text.encode()).hexdigest()[:16])
                    item = {
                        "source": "x" if kind == "x" else "tech_news",
                        "source_id": sid,
                        "channel": "X" if kind == "x" else "科技新闻",
                        "author": it.get("author", ""),
                        "ts": parse_time(it.get("time")) or parse_time(data.get("generated_at")) or ts(),
                        "text": text[:3000],
                        "url": it.get("url", ""),
                    }
                    if self.save(item):
                        new += 1
                shutil.move(str(f), str(inbox / "processed" / f.name))
            except Exception as e:  # noqa: BLE001
                self.log.warning("X 文件解析失败 %s：%s", f.name, e)
                shutil.move(str(f), str(inbox / "failed" / f.name))
        # 记录最近一次收到文件的时间（健康检查用）
        if files:
            self.ctx.db.set_state("x_inbox_last_file", ts())
        return new


class XApiCollector(Collector):
    name = "x"

    def enabled(self) -> bool:
        return self.ctx.cfg.get("x", "mode", "off") == "api"

    def _save_all(self, out: str) -> int:
        data = parse_json(out)
        if isinstance(data, list):
            data = {"items": data}
        new = 0
        for it in data.get("items", []):
            text = (it.get("text") or "").strip()
            if not text:
                continue
            if it.get("why"):
                text += f"\n（Grok 备注：{it['why']}）"
            item = {
                "source": "x", "source_id": str(it.get("id") or it.get("url") or hashlib.md5(text.encode()).hexdigest()[:16]),
                "channel": "X", "author": it.get("author", ""), "ts": parse_time(it.get("time")) or ts(),
                "text": text[:3000], "url": it.get("url", ""),
            }
            if self.save(item):
                new += 1
        return new

    def run(self) -> int:
        cfg = self.ctx.cfg
        xai = XAI(cfg, self.ctx.db)
        since = datetime.now(timezone.utc) - timedelta(hours=2)
        fmt_tip = f"按以下 JSON 格式输出，最多 20 条，只输出 JSON：\n{INBOX_FORMAT}"
        # 1) 关键词搜索：全 X
        prompt = (f"在 X 上搜索过去 2 小时内与以下内容相关的帖子：{stock.x_topics(cfg)}。"
                  "只要有信息量的帖子（新闻、数据、知名人士或公司官方表态），忽略纯情绪帖和广告。" + fmt_tip)
        new = self._save_all(xai.search(prompt, from_iso=since.isoformat()))
        # 2) 你关注的账号：只看这些账号的新帖（xAI 每次最多限定 10 个账号，超过就分批）
        accounts = [str(a).lstrip("@") for a in (cfg.get("x", "accounts", []) or []) if str(a).strip()]
        for i in range(0, len(accounts), 10):
            batch = accounts[i:i + 10]
            prompt = (f"列出这些 X 账号过去 2 小时内发的、和 {stock.name(cfg)} 或它所在行业、宏观市场有关的帖子："
                      f"{'、'.join('@' + a for a in batch)}。闲聊和广告不要。" + fmt_tip)
            new += self._save_all(xai.search(prompt, from_iso=since.isoformat(), handles=batch))
        self.ctx.db.set_state("x_inbox_last_file", ts())
        return new


def write_sample(path):
    """生成一个示例文件，方便测试"""
    sample = json.loads(INBOX_FORMAT)
    path.write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
