"""严格屏蔽 Grok 从 X / 科技新闻抓来的政治、宗教宣传类内容（如明慧网、大纪元一类）：
入库前直接丢弃，不交给 Kimi、不推送、不进报告。飞书群等其他来源不做这项过滤。
- 命中屏蔽词的帖子丢弃，并把发帖账号拉黑，这个账号以后的帖子也一律丢弃；
- config.toml 的 [filter] block_terms 可以追加屏蔽词，block_authors 可以追加要拉黑的 X 账号。"""
from __future__ import annotations

SOURCES = ("x", "tech_news")  # 只管 Grok 送来的消息

DEFAULT_TERMS = [
    # 中文
    "明慧", "法轮", "大法弟子", "李洪志", "真善忍", "迫害仍在继续", "九评", "退党", "三退",
    "天灭中共", "中共暴政", "共匪", "活摘",
    "大纪元", "大紀元", "新纪元周刊", "新唐人", "希望之声", "看中国", "神韵艺术团", "干净世界",
    # 英文
    "minghui", "falun", "dafa", "li hongzhi", "shen yun", "shenyun",
    "epoch times", "epochtimes", "theepochtimes", "ntdtv", "ntd news", "ntd.com",
    "soundofhope", "secretchina", "ganjing",
]


def _cfg_list(cfg, key) -> list[str]:
    try:
        return list(cfg.get("filter", key, []) or [])
    except Exception:  # noqa: BLE001
        return []


def terms(cfg) -> list[str]:
    seen, out = set(), []
    for t in DEFAULT_TERMS + _cfg_list(cfg, "block_terms"):
        t = str(t).strip().lower()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def norm_author(a) -> str:
    return str(a or "").strip().lower().lstrip("@")


def blocked_authors(cfg, db) -> set[str]:
    s = {norm_author(a) for a in (db.get_state("x_blocked_authors") or [])}
    s |= {norm_author(a) for a in _cfg_list(cfg, "block_authors")}
    return {a for a in s if a}


def check(cfg, db, item: dict) -> str | None:
    """X/科技新闻消息命中屏蔽规则则返回原因（并拉黑发帖账号），否则 None"""
    if item.get("source") not in SOURCES:
        return None
    author = norm_author(item.get("author"))
    if author and author in blocked_authors(cfg, db):
        return f"已拉黑账号 @{author}"
    blob = " ".join(str(item.get(k) or "") for k in ("text", "author", "url")).lower()
    for t in terms(cfg):
        if t in blob:
            if author:
                lst = list(db.get_state("x_blocked_authors") or [])
                if author not in lst:
                    db.set_state("x_blocked_authors", lst + [author])
            return f"命中屏蔽词「{t}」"
    return None
