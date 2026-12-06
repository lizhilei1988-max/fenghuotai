"""大盘级重大事件的关键词。
- PRIORITY_TERMS：命中就优先交给 Kimi 判断（不排队）；
- FLOOR_TERMS：最核心的国家级政策词，出现在消息开头（标题位置）且来源可靠（A/B）时，至少标黄、第一时间推送。
  其余情况由 Kimi 按【大盘级重大事件】规则判断，避免券商策略、评论里顺带提一句就被抬级。"""
from __future__ import annotations

import re

FLOOR_TERMS = [
    "国常会", "国务院常务会议", "中央政治局", "政治局会议", "中央汇金", "汇金公司", "平准基金", "证金公司",
    "降准", "下调存款准备金", "印花税", "资本市场投融资综合改革",
]
PRIORITY_TERMS = FLOOR_TERMS + [
    "国家队", "降息", "下调LPR", "稳市", "救市", "活跃资本市场", "特别国债", "中央经济工作会议",
    "中央金融工作会议", "证监会主席", "融资保证金", "暂停IPO", "IPO节奏",
]
HEAD_CHARS = 150


def _plain(text: str) -> str:
    return re.sub(r"<[^>]+>", " ", text or "")


def hits(text: str) -> list[str]:
    """命中的优先词（用于优先判断）"""
    t = text or ""
    return [w for w in PRIORITY_TERMS if w in t]


def floor_hits(text: str) -> list[str]:
    """标题位置命中的核心政策词（用于保底标黄）"""
    head = _plain(text)[:HEAD_CHARS]
    return [w for w in FLOOR_TERMS if w in head]
