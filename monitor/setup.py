"""安装向导：生成和修改 config.toml、选飞书群、生成 X 例行任务说明、让 AI 起草行业知识卡。

每个命令都能"问答式"运行（给人用），也能全部用参数一次给齐（给 AI 助手 / 脚本用，不需要交互）。
改 config.toml 时只改指定的那几行，注释和其他内容原样保留，改完会校验格式。
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


# ---------------- 改 config.toml ----------------
def toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {toml_value(x)}" for k, x in v.items()) + " }"
    if isinstance(v, (list, tuple)):
        if v and all(isinstance(x, dict) for x in v):
            return "[\n" + "".join(f"  {toml_value(x)},\n" for x in v) + "]"
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)


def _section_span(text: str, section: str) -> tuple[int, int] | None:
    m = re.search(rf"^\[{re.escape(section)}\][ \t]*(#[^\n]*)?\n", text, re.M)
    if not m:
        return None
    nxt = re.search(r"^\[", text[m.end():], re.M)
    return m.end(), (m.end() + nxt.start()) if nxt else len(text)


def set_values(path: Path, section: str, values: dict) -> None:
    """把 values 里的键写进 [section]（没有这一段就加在文件末尾），保留注释，写完校验"""
    text = path.read_text(encoding="utf-8")
    span = _section_span(text, section)
    if span is None:
        text = text.rstrip("\n") + f"\n\n[{section}]\n"
        span = _section_span(text, section)
    a, b = span
    body = text[a:b]
    for key, val in values.items():
        new = f"{key} = {toml_value(val)}"
        lines = body.split("\n")
        idx = next((i for i, ln in enumerate(lines) if re.match(rf"^{re.escape(key)}\s*=", ln)), None)
        if idx is None:
            # 插在这一段最后一个非空行后面
            last = max((i for i, ln in enumerate(lines) if ln.strip()), default=-1)
            lines.insert(last + 1, new)
        else:
            end = idx
            rest = lines[idx].split("=", 1)[1].strip()
            multi = (rest.startswith("[") and rest.count("[") > rest.count("]")) or rest.startswith('"""')
            if multi:
                closer = '"""' if rest.startswith('"""') else "]"
                end = idx + 1
                while end < len(lines) and not (lines[end].strip().startswith(closer) or
                                                (closer == '"""' and lines[end].rstrip().endswith('"""'))):
                    end += 1
            tail = re.search(r"\s+#[^\"\]]*$", lines[idx]) if end == idx else None
            lines[idx:end + 1] = [new + (tail.group(0) if tail else "")]
        body = "\n".join(lines)
    out = text[:a] + body + text[b:]
    tomllib.loads(out)  # 格式不对就报错，不会写坏文件
    path.write_text(out, encoding="utf-8")


def ensure_config(path: Path | None = None) -> Path:
    path = Path(path) if path else ROOT / "config.toml"
    if not path.exists():
        shutil.copy(ROOT / "config.example.toml", path)
        print(f"已从 config.example.toml 生成 {path}")
    return path


def _ask(prompt: str, default: str = "", secret: bool = False) -> str:
    if not sys.stdin.isatty():
        return default
    tip = f"（回车 = {default if not secret else '保持不变'}）" if default else ""
    try:
        if secret:
            import getpass
            v = getpass.getpass(f"{prompt}{tip}：")
        else:
            v = input(f"{prompt}{tip}：")
    except EOFError:
        return default
    return v.strip() or default


# ---------------- 常见 AI 服务商预设 ----------------
PROVIDERS: dict[str, dict[str, str]] = {
    "xai": {
        "name": "xAI Grok",
        "base_url": "https://api.x.ai/v1",
        "model": "grok-4.7",
        "link": "https://console.x.ai/",
    },
    "deepseek": {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "link": "https://platform.deepseek.com/",
    },
    "openai": {
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "link": "https://platform.openai.com/",
    },
    "kimi": {
        "name": "Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "link": "https://platform.moonshot.cn/",
    },
}


# ---------------- 基本设置 ----------------
def basic(args) -> Path:
    """股票、AI 接口、微信推送、X 接法。参数给了就直接用，没给且在终端里就问"""
    path = ensure_config(args.config)
    cfg = tomllib.loads(path.read_text(encoding="utf-8"))
    g, api, wx, x = (cfg.get(k, {}) for k in ("general", "api", "wxpusher", "x"))

    prov_key = (getattr(args, "provider", None) or "").strip().lower()
    preset = PROVIDERS.get(prov_key, {}) if prov_key else {}

    code = args.stock or _ask("股票代码（6 位）", g.get("stock_code", ""))
    name = args.name or _ask("股票简称", g.get("stock_name", ""))
    if code:
        if not re.fullmatch(r"\d{6}", code):
            raise SystemExit(f"股票代码应是 6 位数字：{code}")
        set_values(path, "general", {"stock_code": code, "stock_name": name or code})
        if code != g.get("stock_code"):
            print("换了股票：记得运行 python3 run.py draft-profile 起草新的行业知识卡和关键词（或手动改 [stock] 和 keywords.toml）")

    base = args.api_base or preset.get("base_url") or _ask("AI 接口地址 base_url（OpenAI 兼容，如 xAI https://api.x.ai/v1）", api.get("base_url", ""))
    model = args.api_model or preset.get("model") or _ask("模型名", api.get("model", ""))
    key = args.api_key or (args.xai_key if prov_key == "xai" else "") or _ask("AI 接口的 API key", "", secret=True)
    api_name = args.api_name or preset.get("name", "")
    api_link = preset.get("link", "")
    vals = {k: v for k, v in (("base_url", base), ("model", model), ("api_key", key), ("name", api_name), ("link", api_link)) if v}
    if vals:
        set_values(path, "api", vals)

    tok = args.wx_token or _ask("WxPusher appToken", "", secret=True)
    uid = args.wx_uid or _ask("WxPusher 你的 UID（多个用逗号隔开）", ",".join(wx.get("uids", [])))
    vals = {}
    if tok:
        vals["app_token"] = tok
    if uid:
        vals["uids"] = [u.strip() for u in uid.split(",") if u.strip()]
    if vals:
        set_values(path, "wxpusher", vals)

    default_x_mode = "api" if (prov_key == "xai" and (args.xai_key or key)) else x.get("mode", "off")
    mode = args.x_mode or (default_x_mode if prov_key == "xai" and not sys.stdin.isatty() else _ask("X 接法：api / inbox / off", default_x_mode))
    if mode:
        if mode not in ("api", "inbox", "off"):
            raise SystemExit("X 接法只能是 api、inbox、off")
        vals = {"mode": mode}
        xai_key = args.xai_key or (key if prov_key == "xai" and mode == "api" else "")
        if xai_key:
            vals["xai_api_key"] = xai_key
        elif mode == "api" and not x.get("xai_api_key"):
            k = _ask("xAI API key", "", secret=True)
            if k:
                vals["xai_api_key"] = k
        if prov_key == "xai" and mode == "api" and model:
            vals["xai_model"] = model
        if args.x_accounts is not None:
            vals["accounts"] = [a.strip() for a in args.x_accounts.split(",") if a.strip()]
        if args.x_topics:
            vals["search_topics"] = args.x_topics
        set_values(path, "x", vals)
    print(f"已写入 {path}。下一步：python3 run.py check")
    return path


# ---------------- 飞书选群 ----------------
def parse_chats(out: str) -> list[dict]:
    """从 lark-cli im +chat-list 的输出里取出群 id 和群名"""
    found: dict[str, str] = {}
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        data = None

    def walk(o):
        if isinstance(o, dict):
            cid = o.get("chat_id") or (o.get("id") if str(o.get("id", "")).startswith("oc_") else None)
            if cid and str(cid).startswith("oc_"):
                found.setdefault(str(cid), str(o.get("name") or o.get("chat_name") or ""))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    if data is not None:
        walk(data)
    else:
        for cid in re.findall(r"oc_[A-Za-z0-9]+", out):
            found.setdefault(cid, "")
    return [{"id": k, "name": v} for k, v in found.items()]


def feishu(args) -> list[dict]:
    """列出你加入的飞书群，选要监控的写进配置（--chats 指定 id、--match 按群名关键词、--all 全选）"""
    from .config import Config
    from .media import run

    path = ensure_config(args.config)
    cfg = Config(path)
    cli = cfg.get("feishu", "cli", "lark-cli")
    cli = shutil.which(cli) or next((str(c) for c in (Path.home() / ".lark-cli-npm/bin/lark-cli",
                                                        Path("/opt/homebrew/bin/lark-cli"), Path("/usr/local/bin/lark-cli"))
                                     if c.exists()), cli)
    try:
        p = run([cli, "im", "+chat-list", "--as", "user", "--format", "json", "--page-size", "100"])
    except FileNotFoundError:
        raise SystemExit("找不到 lark-cli。安装：npx @larksuite/cli@latest install，然后 lark-cli config init、"
                         "lark-cli auth login --recommend（详见 docs/信息来源接入.md 第一节）")
    out = p.stdout or ""
    chats = parse_chats(out)
    if not chats:
        err = (getattr(p, "stderr", "") or out)[:400]
        raise SystemExit("没读到任何群。请先装好 lark-cli 并登录（见 docs/信息来源接入.md 第一节，或双击 scripts/飞书登录.command）。\n"
                         f"lark-cli 返回：{err}")
    for i, c in enumerate(chats, 1):
        print(f"{i:>3}. {c['name'] or '(无名群)'}  {c['id']}")
    picked: list[dict] = []
    if args.all:
        picked = chats
    elif args.chats:
        want = {x.strip() for x in args.chats.split(",") if x.strip()}
        picked = [c for c in chats if c["id"] in want]
    elif args.match:
        kws = [x.strip() for x in args.match.split(",") if x.strip()]
        picked = [c for c in chats if any(k in c["name"] for k in kws)]
    elif sys.stdin.isatty():
        s = _ask("输入要监控的群序号（用逗号或空格隔开，如 1,3,5）")
        nums = [int(n) for n in re.findall(r"\d+", s)]
        picked = [chats[n - 1] for n in nums if 1 <= n <= len(chats)]
    if not picked:
        print("没有选群，配置没改。可以用 --chats oc_xxx,oc_yyy 或 --match 群名关键词 直接指定。")
        return []
    vals: dict = {"enabled": True, "chats": picked}
    if args.trusted:
        vals["trusted_senders"] = [x.strip() for x in args.trusted.split(",") if x.strip()]
    if cli != cfg.get("feishu", "cli", "lark-cli"):
        vals["cli"] = cli  # 记下完整路径，开机自启时也能找到
    set_values(path, "feishu", vals)
    print(f"已选 {len(picked)} 个群写进配置：" + "、".join(c["name"] or c["id"] for c in picked))
    return picked


# ---------------- X 收件箱：给 Grok Bot 等助手的例行任务说明 ----------------
def x_routine(cfg) -> str:
    from . import stock
    from .collectors.x_source import INBOX_FORMAT

    inbox = cfg.x_inbox
    accounts = [("@" + str(a).lstrip("@")) for a in (cfg.get("x", "accounts", []) or []) if str(a).strip()]
    acc_line = f"\n   另外单独看这些账号的新帖：{'、'.join(accounts)}。" if accounts else ""
    return f"""# 给 Grok Bot（或其他能定时搜索的 AI 助手）的例行任务

把下面整段复制给它，设成例行任务。频率建议（北京时间）：交易日 9:00–15:30 每 30 分钟一次，其他时间每 2 小时一次。

---

你是我的 X 与科技新闻侦察员，只做一件事：定时在 X 和网上搜索最新信息，把结果按固定格式写成 JSON 文件，
保存到我电脑上的文件夹 `{inbox}`。不需要判断重要性、不需要推送、不需要写报告，这些由我电脑上的程序负责。
每次只收集"上一次运行之后"新出现的内容，不重复收集。

1. 在 X 上搜索过去 1 小时（盘外时段为过去 3 小时）内的帖子，关注：{stock.x_topics(cfg)}。{acc_line}
   只要有信息量的帖子（新闻、数据、知名人士或公司官方表态），忽略纯情绪帖和广告。
2. 再在网上搜索同一时段与上面内容相关的重要新闻。
3. 写成 JSON 文件，文件名用当前时间，例如 x_20261123_1030.json，保存到上面的文件夹。
   X 帖子和新闻分成两个文件："kind" 分别填 "x" 和 "tech_news"。
   没有新内容时 items 写空列表 []，但文件照样要写（用来证明你按时运行了）。格式必须严格如下：

{INBOX_FORMAT}
"""


# ---------------- 让 AI 起草行业知识卡和关键词 ----------------
DRAFT_PROMPT = """请为 A 股上市公司 {name}（{code}）起草一套"舆情监控配置"，用中文。只输出一个 JSON 对象，字段：
- aliases：这只股票的其他叫法（英文名、简称、常见外号），数组
- sector：它所在的板块，一句话
- analyst_role：适合分析它的分析师角色，如"专注 A 股白酒行业的资深分析师"
- profile：行业知识卡，6–8 行，每行以【监控对象】【主营业务】【核心逻辑】【重要关联】【常见利好】【常见利空】【注意】之一开头，写具体的公司、产品、指标
- red_examples：什么样的消息"可能当天明显影响股价"，一句话列举，分号隔开
- yellow_examples：什么样的消息"影响中短期预期"，一句话列举，分号隔开
- search_topics：在 X 上搜索要用的中英文关键词，一句话，顿号隔开
- keywords：关键词表，对象，键和含义如下，每个值是词语数组（中英文都要，5–15 个）：
  self（公司本身的各种叫法和代码）、core（股价最核心的驱动因素：关键客户 / 产品 / 原材料等）、
  parent（控股股东或母公司，没有就空数组）、peers（同业公司）、supply（上下游关键环节）、
  clients（大客户）、sector（所在板块的通用词）、themes（行业主题词）
只依据你确定的公开信息，不确定的不要写。"""

KW_LAYOUT = [
    ("circle1_self", "本体", "self"), ("circle1_core", "核心驱动", "core"), ("circle2_parent", "母公司", "parent"),
    ("circle2_peers", "同业", "peers"), ("circle2_supply", "上下游", "supply"), ("circle3_clients", "大客户", "clients"),
    ("tech_sector", "所属板块", "sector"), ("themes", "主题词", "themes"),
]


def draft_profile(args) -> dict:
    from . import stock
    from .config import Config
    from .db import DB
    from .llm import Kimi, parse_json

    path = ensure_config(args.config)
    cfg = Config(path)
    k = Kimi(cfg, DB(cfg.db_path))
    if not k.available:
        raise SystemExit("先在 config.toml 的 [api] 填好 AI 接口（python3 run.py setup），再运行这一步。")
    out = k.chat("你是熟悉 A 股各行业的研究员。", DRAFT_PROMPT.format(name=stock.name(cfg), code=stock.ts_code(cfg)),
                 json_mode=True, max_tokens=4000, purpose="report")
    d = parse_json(out)
    vals = {key: d[key] for key in ("aliases", "sector", "analyst_role", "red_examples", "yellow_examples") if d.get(key)}
    if d.get("profile"):
        prof = d["profile"]
        vals["profile"] = "\n".join(prof) if isinstance(prof, list) else str(prof)
    set_values(path, "stock", vals)
    if d.get("search_topics"):
        set_values(path, "x", {"search_topics": d["search_topics"]})
    kw = d.get("keywords") or {}
    if kw:
        kp = ROOT / "keywords.toml"
        if kp.exists():
            shutil.copy(kp, kp.with_suffix(".toml.bak"))
        lines = [f"# 关键词表：{stock.name(cfg)}（{stock.code(cfg)}），由 AI 起草，请检查后按需修改",
                 "# 作用：给消息打\"优先\"标记、决定是否值得看图读 PDF；不会把消息筛掉。修改后无需重启", ""]
        for sec, label, key in KW_LAYOUT:
            words = [str(w) for w in (kw.get(key) or []) if str(w).strip()]
            if key == "self":
                words = list(dict.fromkeys([stock.name(cfg), stock.code(cfg), *words]))
            if not words:
                continue
            lines += [f"[{sec}]", f"label = {toml_value(label)}", f"words = {toml_value(words)}", ""]
        text = "\n".join(lines)
        tomllib.loads(text)
        kp.write_text(text, encoding="utf-8")
    print("已起草并写入：config.toml 的 [stock]、[x] search_topics" + ("，以及 keywords.toml（旧文件备份为 keywords.toml.bak）" if kw else ""))
    print("AI 写的内容可能有过时或错误的地方，请打开检查一遍。")
    return d
