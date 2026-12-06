"""你关注的那只股票：代码、名称、市场后缀、行业知识卡，全部从 config.toml 读取。

代码里凡是要用到"这只股票"的地方都走这里，换股票只需改配置，不用改代码。
（代码里还留着一些 fii_ 开头的内部名字，比如环节 fii_open / fii_close、复盘数据里的 "fii" 字段，
 这是项目最早盯工业富联（英文 FII）时的历史命名，意思就是"你关注的那只股票"。）
"""
from __future__ import annotations

DEFAULT_CODE = "601138"
DEFAULT_NAME = "工业富联"


def code(cfg) -> str:
    return str(cfg.get("general", "stock_code", DEFAULT_CODE) or DEFAULT_CODE).strip()


def name(cfg) -> str:
    return str(cfg.get("general", "stock_name", DEFAULT_NAME) or DEFAULT_NAME).strip()


def market(c: str) -> str:
    """沪市 SH（6、5、9 开头）、北交所 BJ（4、8、92 开头）、其余深市 SZ"""
    c = str(c)
    if c.startswith("92") or c[:1] in ("4", "8"):
        return "BJ"
    return "SH" if c[:1] in ("5", "6", "9") else "SZ"


def ts_code(cfg) -> str:
    """tushare 写法：601138.SH"""
    c = code(cfg)
    return f"{c}.{market(c)}"


def xq_symbol(cfg) -> str:
    """雪球写法：SH601138"""
    s = cfg.get("xueqiu", "symbol", "")
    if s:
        return str(s)
    c = code(cfg)
    return f"{market(c)}{c}"


def aliases(cfg) -> list[str]:
    """股票的各种叫法（简称、英文名等），用于在文字里认出"说的是这只股票" """
    out = [name(cfg), code(cfg)]
    out += [str(a) for a in (cfg.get("stock", "aliases", []) or []) if a]
    return list(dict.fromkeys(out))


def mentions(cfg, text: str) -> bool:
    low = (text or "").lower()
    return any(a.lower() in low for a in aliases(cfg))


def analyst_role(cfg) -> str:
    return str(cfg.get("stock", "analyst_role", "") or f"熟悉{name(cfg)}所在行业和产业链的 A 股资深分析师")


def knowledge_card(cfg) -> str:
    card = str(cfg.get("stock", "profile", "") or "").strip()
    if card:
        return card
    return (f"【监控对象】{name(cfg)}（{ts_code(cfg)}）。\n"
            "【说明】还没有填写这只股票的行业知识卡（config.toml 的 [stock] profile）。"
            "请根据消息本身和常识判断它与这只股票的关系，不确定时如实说明。")


def x_topics(cfg) -> str:
    """搜 X 时用的关键词（API 模式 / 收件箱模板都用它）"""
    t = cfg.get("x", "search_topics", "") or ""
    if isinstance(t, list):
        t = "、".join(str(x) for x in t)
    return str(t).strip() or f"{name(cfg)}，以及它的母公司、大客户、主要供应商和同业"
