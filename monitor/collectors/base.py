from __future__ import annotations

import logging
from dataclasses import dataclass

from .. import blocklist, macro


@dataclass
class Ctx:
    cfg: object
    db: object
    kw: object
    kimi: object
    cal: object
    pusher: object = None


class Collector:
    name = "base"

    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.log = logging.getLogger(f"collector.{self.name}")

    def enabled(self) -> bool:
        return True

    def run(self) -> int:
        """采集一次，返回新增条数"""
        raise NotImplementedError

    def save(self, item: dict) -> int | None:
        bad = blocklist.check(self.ctx.cfg, self.ctx.db, item)
        if bad:
            self.log.info("已屏蔽一条 X 宣传内容（%s）", bad)
            return None
        m = self.ctx.kw.match(item.get("text") or "")
        item.setdefault("kw_labels", m["labels"])
        item.setdefault("kw_hits", m["hits"])
        item.setdefault("priority", 1 if (m["priority"] or macro.hits(item.get("text") or "")) else 0)
        item.setdefault("tech", 1 if m["tech"] else 0)
        return self.ctx.db.add_item(item)
