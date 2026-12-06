"""AI 切换台：每个环节用哪家 AI、按什么顺序兜底，以及各家的用量和状态。

设置存在数据库 state 表的 ai_switch 里，AI 调度员每次调用前都会读一遍，所以在页面上一点就立刻生效，不用重启。
- chains[环节]   = 按顺序尝试的 AI 列表，第一个是首选，用不了就自动往下接
- models[环节][AI] = 该环节在这家 AI 里用哪个模型（目前反重力和 Grok 可选）
- paused[AI]     = 手动停用（例如套餐额度快没了）：停用后所有环节都跳过它
- caps[AI]       = 每日调用上限（Grok 和搜 X 共用额度、Devin 额度少，所以设上限）
"""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path

PROVIDERS = {
    # 通用 API（OpenAI 兼容）：默认的主力。内部编号叫 kimi 是历史原因，名字和链接按 config.toml 的 [api] 显示
    "kimi": {"name": "通用 API", "full": "通用 API（OpenAI 兼容接口）",
             "link": "",
             "tip": "按你在 config.toml [api] 里填的服务商计费或计额度。查看剩余：到该服务商的控制台看"},
    "agy": {"name": "反重力", "full": "谷歌反重力（可选，用 Google AI 订阅额度）",
            "link": "https://antigravity.google/",
            "tip": "额度每 5 小时刷新。查看剩余：反重力里点模型菜单最下面的「查看用量」"},
    "grok": {"name": "Grok", "full": "Grok 命令行（可选，用 SuperGrok 订阅额度）",
             "link": "https://grok.com/",
             "tip": "每周一个额度池，和 Grok Bot 搜 X 共用。查看剩余：grok.com 的设置里看用量，或在 Grok 命令行里输入 /usage"},
    "devin": {"name": "Devin", "full": "Devin 命令行（可选，用 Devin 会员额度）",
              "link": "https://app.devin.ai/",
              "tip": "会员额度少，只建议用在每天一两次的分析上。查看剩余：Devin 的设置里看用量"},
}
ORDER = ["kimi", "agy", "grok", "devin"]

# (环节, 名称, 说明, 默认顺序, 可选的 AI)
TASKS = [
    ("judge", "逐条判断消息", "飞书、X、雪球、公告的每条消息定级（含每日抽查）。每天两三百次，用量最大",
     ["kimi", "agy", "grok"], ["kimi", "agy", "grok"]),
    ("report", "报告和整理", "早报、午报、收盘报、晚报、周报、飞书群整理、雪球整理、专报。每天十几次",
     ["kimi", "agy", "grok"], ["kimi", "agy", "grok"]),
    ("deep", "红色深度分析、异动原因", "红色消息推送里的分析，关注个股异动时找原因。每天几次",
     ["kimi", "agy", "grok"], ["kimi", "agy", "grok"]),
    ("fupan", "复盘三图结论", "复盘工作台收盘后的一句话盘面结论。每个交易日 1 次",
     ["kimi", "agy"], ["kimi", "agy", "grok", "devin"]),
    ("fii_open", "个股开盘初稿", "9:33 写，交易日开盘后的第一份分析。每个交易日 1 次",
     ["kimi", "agy"], ["kimi", "agy", "grok", "devin"]),
    ("fii_close", "个股收盘分析", "15:50 写，推到微信。每个交易日 1 次",
     ["kimi", "devin", "agy"], ["kimi", "devin", "agy", "grok"]),
    ("vision", "看图识字", "飞书群里的图片。每天几次，要求通用 API 的模型能看图（[api] vision_enabled）",
     ["kimi"], ["kimi"]),
]
TASK_MAP = {t[0]: t for t in TASKS}

# 每个环节在各家默认用的模型（空 = 那家的默认模型）
DEFAULT_MODELS = {
    "judge": {"agy": "gemini-4-hydrogen"},
    "report": {"agy": "gemini-4-neon"},
    "deep": {"agy": "gemini-4-neon"},
    "fupan": {"agy": "gemini-4-neon"},
    "fii_open": {"agy": "claude-opus-5-5-high"},
    "fii_close": {"agy": "claude-opus-5-5-high"},
}
MODEL_CHOICES = {
    "agy": [("gemini-4-hydrogen", "Gemini 4 Hydrogen（快、省）"), ("gemini-4-neon", "Gemini 4 Neon（深度分析）"),
            ("gemini-4-carbon", "Gemini 4 Carbon（最强、最贵）"), ("claude-opus-5-5-high", "Claude Opus 5.5"),
            ("claude-sonnet-5-5-high", "Claude Sonnet 5.5")],
    "grok": [("", "默认模型"), ("grok-4.7-build-fast", "grok-4.7-build-fast（快）"), ("grok-4.6", "grok-4.6")],
}
DEFAULT_CAPS = {"grok": 150, "devin": 2}
KEY = "ai_switch"


def refresh_labels(cfg):
    """按配置里 [api] 的 name / link 更新通用 API 在页面上的显示名"""
    try:
        name = cfg.get("kimi", "name", "") or ("Kimi" if not cfg.get("kimi", "base_url", "") else "通用 API")
        PROVIDERS["kimi"]["name"] = name
        PROVIDERS["kimi"]["full"] = f"{name}（OpenAI 兼容接口）"
        PROVIDERS["kimi"]["link"] = cfg.get("kimi", "link", "") or ""
    except Exception:  # noqa: BLE001
        pass


def defaults() -> dict:
    return {"chains": {t[0]: list(t[3]) for t in TASKS}, "models": copy.deepcopy(DEFAULT_MODELS),
            "paused": {}, "caps": dict(DEFAULT_CAPS), "log": []}


def load(db) -> dict:
    s = defaults()
    try:
        saved = db.get_state(KEY) or {}
    except Exception:  # noqa: BLE001
        saved = {}
    if isinstance(saved, dict):
        for k in ("chains", "models", "paused", "caps"):
            if isinstance(saved.get(k), dict):
                for kk, v in saved[k].items():
                    if k == "models" and isinstance(v, dict):
                        s["models"].setdefault(kk, {}).update(v)
                    else:
                        s[k][kk] = v
        if isinstance(saved.get("log"), list):
            s["log"] = saved["log"][-40:]
    # 只保留合法的 AI
    for t, chain in list(s["chains"].items()):
        allowed = TASK_MAP[t][4] if t in TASK_MAP else ORDER
        s["chains"][t] = [p for p in chain if p in allowed] if isinstance(chain, list) else list(TASK_MAP[t][3])
    return s


def save(db, s: dict):
    db.set_state(KEY, {k: s[k] for k in ("chains", "models", "paused", "caps", "log")})


def model_for(s: dict, task: str, prov: str) -> str:
    return ((s.get("models") or {}).get(task) or {}).get(prov, "") or ""


def is_paused(s: dict, prov: str) -> bool:
    v = (s.get("paused") or {}).get(prov)
    if not v:
        return False
    return v == -1 or time.time() < float(v)


def _log(s: dict, text: str):
    from .timeutil import now_bj
    s.setdefault("log", []).append({"t": now_bj().strftime("%m-%d %H:%M"), "text": text})
    s["log"] = s["log"][-40:]


def apply(db, action: dict) -> tuple[dict, str]:
    """页面或远程请求的操作。返回 (新设置, 一句话说明)"""
    s = load(db)
    a = action.get("action")
    task = action.get("task")
    prov = action.get("provider")
    name = lambda p: PROVIDERS.get(p, {}).get("name", p)  # noqa: E731
    if a == "primary":  # 一键设为首选：把它挪到最前面，其余顺序不变
        if task not in TASK_MAP or prov not in TASK_MAP[task][4]:
            raise ValueError("这个环节不能用这家 AI")
        chain = [p for p in s["chains"][task] if p != prov]
        s["chains"][task] = [prov] + chain
        msg = f"{TASK_MAP[task][1]}：首选改为 {name(prov)}（兜底：{'→'.join(name(p) for p in chain) or '无'}）"
    elif a == "chain":  # 整条顺序
        chain = [p for p in (action.get("chain") or []) if p in TASK_MAP.get(task, (0, 0, 0, 0, []))[4]]
        if task not in TASK_MAP or not chain:
            raise ValueError("至少要留一家 AI")
        s["chains"][task] = list(dict.fromkeys(chain))
        msg = f"{TASK_MAP[task][1]}：顺序改为 {'→'.join(name(p) for p in s['chains'][task])}"
    elif a == "all_primary":  # 所有能用它的环节都改成它做首选
        changed = []
        for t, chain in s["chains"].items():
            if prov in TASK_MAP[t][4] and prov != "devin":
                s["chains"][t] = [prov] + [p for p in chain if p != prov]
                changed.append(TASK_MAP[t][1])
        msg = f"{'、'.join(changed)}：首选都改为 {name(prov)}"
    elif a == "model":
        if task not in TASK_MAP or prov not in MODEL_CHOICES:
            raise ValueError("这家 AI 不能选模型")
        m = str(action.get("model", ""))
        if m not in [c[0] for c in MODEL_CHOICES[prov]]:
            raise ValueError("不认识的模型")
        s["models"].setdefault(task, {})[prov] = m
        msg = f"{TASK_MAP[task][1]}：{name(prov)} 改用 {m or '默认模型'}"
    elif a == "pause":
        if prov not in PROVIDERS:
            raise ValueError("不认识的 AI")
        hours = float(action.get("hours") or 0)
        s["paused"][prov] = -1 if hours <= 0 else time.time() + hours * 3600
        msg = f"停用 {name(prov)}" + ("（直到手动恢复）" if hours <= 0 else f"（{hours:g} 小时后自动恢复）") + "，用到它的环节自动改用下一家"
    elif a == "resume":
        if prov not in PROVIDERS:
            raise ValueError("不认识的 AI")
        s["paused"].pop(prov, None)
        for k in (f"{prov}_blocked_until",):  # 顺便清掉自动暂停，马上重试
            db.set_state(k, 0)
        msg = f"恢复使用 {name(prov)}"
    elif a == "cap":
        if prov not in DEFAULT_CAPS:
            raise ValueError("这家 AI 没有每日上限")
        n = max(0, min(2000, int(action.get("n") or 0)))
        s["caps"][prov] = n
        msg = f"{name(prov)} 每日上限改为 {n} 次"
    elif a == "reset":
        keep = s.get("log", [])
        s = defaults()
        s["log"] = keep
        msg = "全部恢复为默认分工"
    else:
        raise ValueError("不认识的操作")
    _log(s, msg)
    save(db, s)
    return s, msg


# ---------------- 用量和状态（给页面看） ----------------
def _bj_midnight() -> int:
    from .timeutil import now_bj
    n = now_bj()
    return int(n.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def kinds(prov: str) -> str:
    return {"agy": "kind='agy'", "grok": "kind='grok'", "kimi": "kind IN ('kimi','vision')",
            "devin": "kind LIKE 'devin%'"}[prov]


def count_today(db, prov: str) -> int:
    r = db.one(f"SELECT COUNT(*) n FROM calls WHERE ts>=? AND {kinds(prov)}", (_bj_midnight(),))
    return int(r["n"] or 0) if r else 0


def usage(db) -> dict:
    now = int(time.time())
    out = {}
    wins = {"h5": now - 5 * 3600, "today": _bj_midnight(), "d7": now - 7 * 86400}
    for p in ORDER:
        u = {}
        for w, since in wins.items():
            r = db.one(f"SELECT COUNT(*) n, COALESCE(SUM(tokens),0) t FROM calls WHERE ts>=? AND {kinds(p)}", (since,))
            u[w] = {"calls": int(r["n"] or 0), "tokens": int(r["t"] or 0)}
        out[p] = u
    # 每个环节今天各家用了几次
    per = {}
    try:
        for r in db.q("SELECT task, kind, COUNT(*) n FROM calls WHERE ts>=? AND task IS NOT NULL GROUP BY task, kind",
                      (_bj_midnight(),)):
            prov = "kimi" if r["kind"] in ("kimi", "vision") else ("devin" if str(r["kind"]).startswith("devin") else r["kind"])
            per.setdefault(r["task"], {})[prov] = per.setdefault(r["task"], {}).get(prov, 0) + int(r["n"])
    except Exception:  # noqa: BLE001
        pass
    # 最近 24 小时每小时用量（迷你柱状图）
    spark = {}
    for p in ORDER:
        rows = db.q(f"SELECT (ts-?)/3600 h, COUNT(*) n FROM calls WHERE ts>=? AND {kinds(p)} GROUP BY h",
                    (now - 24 * 3600, now - 24 * 3600))
        arr = [0] * 24
        for r in rows:
            i = int(r["h"])
            if 0 <= i < 24:
                arr[i] = int(r["n"])
        spark[p] = arr
    return {"providers": out, "per_task": per, "spark": spark}


def provider_state(cfg, db, s: dict | None = None, kimi=None) -> dict:
    """每家 AI 现在能不能用、为什么"""
    from .timeutil import fmt
    s = s or load(db)
    now = time.time()
    st = {}

    def until_txt(u):
        return fmt(int(u), "%m-%d %H:%M")

    # 反重力
    from . import agy
    a = {"installed": agy.AGY.exists()}
    bu = float(db.get_state("agy_blocked_until") or 0)
    if not cfg.get("antigravity", "enabled", False):
        a.update(ok=False, why="没有启用（可选，config.toml 的 [antigravity] enabled）")
    elif not a["installed"]:
        a.update(ok=False, why="没有安装反重力命令行")
    elif now < bu:
        a.update(ok=False, why=f"{db.get_state('agy_block_reason') or '暂停'}；北京时间 {until_txt(bu)} 自动恢复", until=bu)
    else:
        a.update(ok=True, why="正常")
    st["agy"] = a
    # Grok
    from . import grok_cli
    g = {"installed": bool(grok_cli.find())}
    bu = float(db.get_state("grok_blocked_until") or 0)
    gs = db.get_state("grok_status") or "未探测"
    cap = int(s["caps"].get("grok", DEFAULT_CAPS["grok"]))
    used = count_today(db, "grok")
    if not cfg.get("grok_cli", "enabled", False):
        g.update(ok=False, why="没有启用（可选，config.toml 的 [grok_cli] enabled）")
    elif not g["installed"]:
        g.update(ok=False, why="没有安装 Grok 命令行")
    elif gs != "可用":
        g.update(ok=False, why=f"Grok 命令行状态：{gs}")
    elif now < bu:
        g.update(ok=False, why=f"{db.get_state('grok_block_reason') or '暂停'}；北京时间 {until_txt(bu)} 自动恢复", until=bu)
    elif used >= cap:
        g.update(ok=False, why=f"今天已用 {used} 次，到了每日上限 {cap} 次（防止挤掉 Grok Bot 搜 X）")
    else:
        g.update(ok=True, why=f"正常（今天 {used}/{cap} 次）")
    g["used_today"], g["cap"] = used, cap
    st["grok"] = g
    # 通用 API
    kk = {"installed": bool(cfg.get("kimi", "api_key", ""))}
    if kimi is None:
        why = ""
        rl = float(db.get_state("kimi_rate_limited_until") or 0)
        if now < rl:
            why = f"{PROVIDERS['kimi']['name']} 限流，北京时间 {until_txt(rl)} 再试"
    else:
        why = kimi.block_reason("judge")
    if not kk["installed"]:
        kk.update(ok=False, why="没有填密钥（config.toml 的 [api] api_key）")
    elif why:
        kk.update(ok=False, why=why)
    else:
        kk.update(ok=True, why="正常")
    st["kimi"] = kk
    # Devin
    from . import devin
    from .timeutil import now_bj
    dv = {"installed": bool(devin.find(cfg))}
    cap = int(s["caps"].get("devin", DEFAULT_CAPS["devin"]))
    used = int(db.get_state(f"devin_calls:{now_bj():%Y-%m-%d}") or 0)
    bu = float(db.get_state("devin_blocked_until") or 0)
    ds = db.get_state("devin_status") or "未探测"
    if not cfg.get("devin", "enabled", False):
        dv.update(ok=False, why="没有启用（可选，config.toml 的 [devin] enabled）")
    elif ds != "可用":
        dv.update(ok=False, why=f"Devin 状态：{ds}")
    elif now < bu:
        dv.update(ok=False, why=f"额度用完或出错，北京时间 {until_txt(bu)} 再试", until=bu)
    elif used >= cap:
        dv.update(ok=False, why=f"今天已用 {used} 次，到了每日上限 {cap} 次")
    else:
        dv.update(ok=True, why=f"正常（今天 {used}/{cap} 次，模型 {db.get_state('devin_model') or '默认'}）")
    dv["used_today"], dv["cap"] = used, cap
    st["devin"] = dv
    for p in ORDER:
        st[p]["paused"] = is_paused(s, p)
        if st[p]["paused"]:
            v = s["paused"][p]
            st[p]["ok"] = False
            st[p]["why"] = "你手动停用了" + ("" if v == -1 else f"，北京时间 {until_txt(v)} 自动恢复")
    return st


def status(cfg, db, kimi=None) -> dict:
    refresh_labels(cfg)
    s = load(db)
    ps = provider_state(cfg, db, s, kimi)
    tasks = []
    for key, name, desc, _d, allowed in TASKS:
        chain = s["chains"][key]
        eff = next((p for p in chain if ps[p]["ok"]), None)
        last = db.get_state(f"ai_last:{key}") or {}
        tasks.append({"key": key, "name": name, "desc": desc, "allowed": allowed, "chain": chain,
                      "effective": eff, "models": {p: model_for(s, key, p) for p in allowed}, "last": last})
    from .timeutil import now_bj
    return {"now": now_bj().strftime("%Y-%m-%d %H:%M:%S"), "providers": {p: {**PROVIDERS[p], **ps[p]} for p in ORDER},
            "order": ORDER, "tasks": tasks, "usage": usage(db), "caps": s["caps"],
            "model_choices": MODEL_CHOICES, "log": list(reversed(s.get("log", [])))[:20],
            "extra": {"grok_bot": _grok_bot(cfg, db)}}


def _grok_bot(cfg, db) -> dict:
    """X 收件箱（Grok Bot 等外部助手写进来的，不归切换台管，只显示最近一次交来结果的时间）"""
    from .timeutil import fmt
    d = Path(cfg.get("x", "inbox_dir", str(Path(cfg.data_dir) / "x_inbox"))).expanduser()
    try:
        files = [p for p in d.rglob("*") if p.is_file()]
        last = max((p.stat().st_mtime for p in files), default=0)
    except Exception:  # noqa: BLE001
        last = 0
    return {"last": fmt(int(last), "%m-%d %H:%M") if last else "无", "minutes": int((time.time() - last) / 60) if last else None}


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)
