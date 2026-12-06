"""测试用配置：从 config.example.toml 生成。

legacy=True 时还原"原作者自己的用法"：Kimi 会员接口 + 反重力 / Grok / Devin 全部启用、
飞书 / X 收件箱 / 雪球 / SEC 打开，切换台按"订阅额度优先"的顺序排。老的测试都基于这套用法。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LEGACY_CHAINS = {
    "judge": ["agy", "grok", "kimi"], "report": ["agy", "grok", "kimi"], "deep": ["agy", "grok", "kimi"],
    "fupan": ["agy", "kimi"], "fii_open": ["agy", "kimi"], "fii_close": ["devin", "agy", "kimi"], "vision": ["kimi"],
}


def _set(text: str, section: str, key: str, value: str) -> str:
    """改某一段里某个键的值（只改第一次出现）"""
    m = re.search(rf"^\[{re.escape(section)}\][^\n]*\n((?:(?!^\[).*\n?)*)", text, re.M)
    assert m, section
    body, n = re.subn(rf"^{key}\s*=.*$", f"{key} = {value}", m.group(1), count=1, flags=re.M)
    if not n:
        body = f"{key} = {value}\n" + body
    return text[:m.start(1)] + body + text[m.end(1):]


def make_config(tmp, api_key: str = "k", legacy: bool = False) -> Path:
    tmp = Path(tmp)
    t = (ROOT / "config.example.toml").read_text(encoding="utf-8")
    t = t.replace('data_dir = "~/fenghuotai_data"', f'data_dir = "{tmp}"')
    t = t.replace('inbox_dir = "~/fenghuotai_data/x_inbox"', f'inbox_dir = "{tmp}/x_inbox"')
    t = t.replace("dry_run = false", "dry_run = true")
    t = _set(t, "api", "api_key", f'"{api_key}"')
    if legacy:
        t = t.replace('base_url = "https://api.deepseek.com"\n', "").replace('model = "deepseek-chat"\n', "")
        t = t.replace('name = "通用 API"               #', 'name = "Kimi"  #')
        t = _set(t, "api", "provider", '"code"')
        t = _set(t, "api", "max_output_tokens", "32000")
        t = _set(t, "api", "reasoning_headroom", "6000")
        t = _set(t, "api", "vision_enabled", "true")
        for sec in ("antigravity", "grok_cli", "devin", "feishu", "xueqiu"):
            t = _set(t, sec, "enabled", "true")
        t = _set(t, "x", "mode", '"inbox"')
        t = _set(t, "sec", "enabled", "true")
        t = _set(t, "sec", "user_agent", '"fenghuotai-test test@example.com"')
    p = tmp / "config.toml"
    p.write_text(t, encoding="utf-8")
    return p


def use_legacy_chains(db):
    from monitor import aiswitch
    s = aiswitch.load(db)
    s["chains"].update({k: list(v) for k, v in LEGACY_CHAINS.items()})
    aiswitch.save(db, s)
