"""通用 AI 接口（OpenAI 兼容，判断、写报告、看图）与 xAI（X 的 API 模式）客户端。
历史原因，通用接口的类名叫 Kimi、在切换台里的内部编号是 kimi；它可以接任何兼容 OpenAI 的服务。"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

import requests

log = logging.getLogger(__name__)


class ContentFiltered(RuntimeError):
    """Kimi 内容审核拒绝了这次请求（消息里有被平台拦截的内容）：换参数重试没用，要把那条消息挑出来"""


class BudgetExceeded(Exception):
    pass


WINDOW = 5 * 3600


class Kimi:
    def __init__(self, cfg, db):
        k = cfg.section("kimi")  # 配置里的 [api]（旧名 [kimi]）
        self.key = k.get("api_key", "")
        if k.get("base_url"):  # 通用写法：任何 OpenAI 兼容接口（DeepSeek、Kimi 开放平台、通义千问、智谱……）
            self.provider = "api"
            self.base = str(k["base_url"]).rstrip("/")
            self.model = k.get("model", "")
        elif k.get("provider", "open") == "code":
            self.provider = "code"
            self.base = k.get("code_base_url", "https://api.kimi.com/coding/v1").rstrip("/")
            self.model = k.get("code_model", "kimi-for-coding")
        else:
            self.provider = "open"
            self.base = k.get("open_base_url", "https://api.moonshot.cn/v1").rstrip("/")
            self.model = k.get("open_model", "kimi-k2.6")
        self.vision_model = k.get("vision_model") or self.model
        self.vision_enabled = k.get("vision_enabled", False)
        self.label = k.get("name") or ("通用 API" if self.provider == "api" else "Kimi")
        self.temperature = k.get("temperature", 0.2)
        self.timeout = k.get("timeout_seconds", 180)
        self.per_5h = int(k.get("requests_per_5h", 250))
        self.reserve = int(k.get("report_reserve", 30))
        self.vision_max = k.get("vision_max_per_day", 60)
        self.extra = k.get("extra_body", {}) or {}
        # 会员版 Kimi 是"先思考再回答"的模型，思考过程也计入输出上限（max_tokens）。
        # 上限给得太紧，想久一点正文就被截断甚至为空，所以每次调用额外多留这么多
        self.headroom = int(k.get("reasoning_headroom", 6000))
        self.max_output = int(k.get("max_output_tokens", 32000))
        self._tl = threading.local()  # 记录本线程最近一次调用的结束原因、用量，用于诊断和重试
        self.db = db
        # 会员版 Kimi（kimi-for-coding）只接受 temperature=1，干脆不传
        self._strip = {"temperature"} if (self.provider == "code" or k.get("no_temperature")) else set()
        self.db.x("CREATE TABLE IF NOT EXISTS calls (ts INTEGER, kind TEXT)")
        self.db.x("CREATE INDEX IF NOT EXISTS idx_calls_ts ON calls(ts)")
        try:  # 记下每次调用实际用了多少 token（会员版 Kimi 按 token 计 5 小时额度，不是按次数）
            self.db.x("ALTER TABLE calls ADD COLUMN tokens INTEGER")
        except Exception:  # noqa: BLE001
            pass
        self.rate_limited_until = float(self.db.get_state("kimi_rate_limited_until") or 0)

    @property
    def available(self) -> bool:
        return bool(self.key)

    # ---------- 额度管家 ----------
    def used_5h(self) -> int:
        import time as _t
        r = self.db.one("SELECT COUNT(*) n FROM calls WHERE ts>? AND kind IN ('kimi','vision')", (int(_t.time()) - WINDOW,))
        return r["n"]

    def tokens_5h(self) -> int:
        r = self.db.one("SELECT COALESCE(SUM(tokens),0) t FROM calls WHERE ts>? AND kind IN ('kimi','vision')",
                        (int(time.time()) - WINDOW,))
        return int(r["t"] or 0)

    def token_limit(self) -> int:
        """Kimi 官方 5 小时 token 限额的估计值：上次被 Kimi 限流（429）时，近 5 小时实际用掉的 token 数"""
        return int(self.db.get_state("kimi_token_limit_5h") or 0)

    def token_budget(self, purpose: str = "judge") -> int:
        """自己主动节流的线：判断用到限额的 80% 就停，留出余量给报告（报告可用到 95%）"""
        lim = self.token_limit()
        if not lim:
            return 0
        return int(lim * (0.95 if purpose == "report" else 0.80))

    def block_reason(self, purpose: str = "judge") -> str:
        """现在为什么不能调用（空字符串 = 可以调用）"""
        from .timeutil import fmt
        if time.time() < self.rate_limited_until:
            return (f"{self.label} 官方限流（返回 429），额度暂时用完，"
                    f"系统暂停调用，北京时间 {fmt(int(self.rate_limited_until), '%H:%M')} 再试")
        budget = self.token_budget(purpose)
        if budget and self.tokens_5h() >= budget:
            return (f"为避免再触发 {self.label} 限流，系统主动放慢：近 5 小时已用约 {self.tokens_5h() // 10000} 万 token，"
                    f"{self.label} 上次在约 {self.token_limit() // 10000} 万 token 时限流")
        cap = self.per_5h if purpose == "report" else self.per_5h - self.reserve
        if self.used_5h() >= cap:
            return f"本系统自设的 {self.label} 5 小时调用次数上限已到（近 5 小时已调用 {self.used_5h()} 次）"
        return ""

    def remaining(self, purpose: str = "judge") -> int:
        """purpose='report' 可以动用预留额度"""
        if self.block_reason(purpose):
            return 0
        cap = self.per_5h if purpose == "report" else self.per_5h - self.reserve
        return max(1, cap - self.used_5h())

    def pressure(self) -> float:
        """额度紧张程度 0~1，用于自动加大打包量、拉长间隔（次数和 token 两个口径取更紧的）"""
        p = self.used_5h() / max(1, self.per_5h - self.reserve)
        budget = self.token_budget("judge")
        if budget:
            p = max(p, self.tokens_5h() / budget)
        return min(1.0, p)

    def _record(self, kind: str) -> int:
        import time as _t
        rid = self.db.x("INSERT INTO calls(ts,kind) VALUES(?,?)", (int(_t.time()), kind))
        self.db.bump_usage(kind)
        return rid

    def _record_tokens(self, rid):
        u = (self.last_meta().get("usage") or {})
        n = u.get("total_tokens") or ((u.get("prompt_tokens") or 0) + (u.get("completion_tokens") or 0))
        if rid and n:
            try:
                self.db.x("UPDATE calls SET tokens=? WHERE rowid=?", (int(n), rid))
            except Exception:  # noqa: BLE001
                pass

    # 遇到 400 时依次去掉的参数（部分 Kimi 模型固定 temperature，不接受自定义）
    _OPTIONAL = ("temperature", "response_format", "top_p")

    # ---------- 诊断信息（按线程记录，多个线程同时调用互不干扰） ----------
    def _set_meta(self, meta: dict):
        tl = getattr(self, "_tl", None)
        if tl is not None:
            tl.meta = meta

    def last_meta(self) -> dict:
        tl = getattr(self, "_tl", None)
        return dict(getattr(tl, "meta", None) or {}) if tl is not None else {}

    def _post(self, payload: dict) -> str:
        last_err = None
        timeouts = 0
        strip = set(getattr(self, "_strip", set()))
        for attempt in range(4):
            body = {k: v for k, v in {**payload, **self.extra}.items() if k not in strip}
            if "max_tokens_cap" in strip and body.get("max_tokens", 0) > 16384:
                body["max_tokens"] = 16384
            # 非流式调用要等模型整段写完才返回：输出上限越大，等待时间给得越长
            read_timeout = max(self.timeout, 60 + int(body.get("max_tokens") or 0) // 100)
            t0 = time.time()
            try:
                r = requests.post(
                    f"{self.base}/chat/completions",
                    headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
                    json=body,
                    timeout=(min(30, self.timeout), read_timeout),
                )
            except requests.Timeout as e:
                last_err = f"等待 {read_timeout} 秒仍未返回（{e}）"
                timeouts += 1
                if timeouts >= 2:  # 连续超时说明模型这次写得太久，别再空等
                    break
                continue
            except requests.RequestException as e:
                last_err = str(e)
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code == 429:
                # 会员额度触发限流：暂停 20 分钟，期间消息先存着；
                # 同时记下此刻近 5 小时用掉的 token 数，作为 Kimi 官方限额的估计，以后提前放慢、不再撞线
                self.rate_limited_until = time.time() + 20 * 60
                self.db.set_state("kimi_rate_limited_until", self.rate_limited_until)
                used = self.tokens_5h()
                if used > 100000:
                    self.db.set_state("kimi_token_limit_5h", used)
                log.warning("%s 限流（429），近 5 小时已用 %d token：%s", self.label, used, r.text[:200])
                raise BudgetExceeded(self.block_reason())
            if r.status_code >= 500:
                last_err = f"HTTP {r.status_code}: {r.text[:200]}"
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code == 400 and "content_filter" in r.text:
                ref = ""
                try:
                    cf = (r.json().get("error") or {}).get("innererror", {}).get("content_filter_result", {})
                    ref = " ".join(str(v.get("ref", "")) for v in cf.values() if isinstance(v, dict))[:40]
                except Exception:  # noqa: BLE001
                    pass
                raise ContentFiltered(f"{self.label} 内容审核拒绝（触发内容：{ref or '未知'}）")
            if r.status_code == 400:
                last_err = f"HTTP 400: {r.text[:300]}"
                log.warning("%s 返回 400：%s", self.label, r.text[:300])
                cur = int(body.get("max_tokens") or 0)
                if "max_tokens" in r.text and cur:
                    # 输出上限超过了服务商允许的范围（如 "valid range of max_tokens is [1, 8192]"）：照它说的上限改小
                    nums = [int(n) for n in re.findall(r"\d{3,7}", r.text) if 256 <= int(n) < cur]
                    if nums:
                        self.max_output = max(nums)
                        payload = {**payload, "max_tokens": min(cur, self.max_output)}
                        log.warning("%s 的输出上限改为 %d", self.label, self.max_output)
                        continue
                nxt = next((k for k in self._OPTIONAL if k in body), None)
                if nxt:
                    strip.add(nxt)
                elif "max_tokens_cap" not in strip:
                    strip.add("max_tokens_cap")
                else:
                    break
                self._strip = strip  # 记住，之后的请求不再带这个参数
                continue
            if r.status_code in (401, 403):
                raise RuntimeError(f"{self.label} 密钥无效或无权限（HTTP {r.status_code}）：{r.text[:200]}")
            if r.status_code >= 400:
                last_err = f"HTTP {r.status_code}: {r.text[:300]}"
                break
            data = r.json()
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            content = msg.get("content") or ""
            meta = {
                "finish_reason": choice.get("finish_reason"),
                "usage": data.get("usage") or {},
                "reasoning_chars": len(msg.get("reasoning_content") or ""),
                "content_chars": len(content),
                "max_tokens": body.get("max_tokens"),
                "seconds": round(time.time() - t0, 1),
            }
            self._set_meta(meta)
            if meta["finish_reason"] == "length" or not content.strip():
                log.warning("%s 输出不完整：%s", self.label, describe_meta(meta))
            return content
        raise RuntimeError(f"{self.label} 调用失败：{last_err}")

    def chat(self, system: str, user: str, json_mode: bool = False, max_tokens: int = 8000,
             purpose: str = "judge", headroom: int | None = None) -> str:
        """max_tokens 是给正文的预算；实际上限 = 正文预算 + 思考余量（不超过 max_output_tokens）"""
        if not self.available:
            raise RuntimeError(f"未配置 {self.label} 的 API key")
        why = self.block_reason(purpose)
        if why:
            raise BudgetExceeded(why)
        rid = self._record("kimi")
        self._set_meta({})
        extra = self.headroom if headroom is None else headroom
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": max(1, min(self.max_output, max_tokens + extra)),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            return self._post(payload)
        finally:
            self._record_tokens(rid)

    def chat_json(self, system: str, user: str, max_tokens: int = 8000, purpose: str = "judge",
                  partial_key: str | None = None):
        """让模型只输出 JSON 并解析（不依赖 response_format，部分接口不支持，靠提示词 + 容错解析）。
        - 输出被截断或为空：把输出上限翻倍，重试一次；
        - 仍不完整且给了 partial_key：从截断的输出里抢救出已经写完整的条目，
          返回 {partial_key: [...], "_partial": True}，没写完的留给下一轮。"""
        prompt = user + "\n\n只输出 JSON，不要任何其他文字。"
        total = max(1, min(self.max_output, max_tokens + self.headroom))
        out, err, meta = "", None, {}
        for attempt in range(2):
            out = self.chat(system, prompt, max_tokens=total, purpose=purpose, headroom=0)
            meta = self.last_meta()
            try:
                return parse_json(out)
            except ValueError as e:
                err = e
            cut = meta.get("finish_reason") == "length" or not (out or "").strip()
            if attempt == 0 and cut and total < self.max_output:
                total = min(self.max_output, total * 2)
                log.warning("%s 输出被截断或为空，输出上限放大到 %d 重试", self.label, total)
                continue
            break
        if partial_key:
            items = salvage_list(out, partial_key)
            if items:
                log.warning("%s 输出不完整，先用已写完整的 %d 条，其余下一轮再判（%s）", self.label, len(items), describe_meta(meta))
                return {partial_key: items, "_partial": True}
        raise ValueError(f"{err}｜{describe_meta(meta)}" if meta else str(err))

    def describe_image(self, data_url: str, hint: str = "") -> str:
        if not self.available or not self.vision_enabled:
            return ""
        if self.db.usage("vision") >= self.vision_max or self.remaining("judge") <= 5:
            return ""
        rid = self._record("vision")
        self._set_meta({})
        payload = {
            "model": self.vision_model,
            "temperature": 0.1,
            "max_tokens": min(self.max_output, 800 + self.headroom),
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": data_url}},
                        {
                            "type": "text",
                            "text": (
                                "这是股票交流群里的一张图片。请用不超过 150 字说明图中的关键信息："
                                "如果是走势图，说清标的、时间段和走势；如果是表格或数据，列出关键数字；"
                                "如果是新闻或公告截图，概括要点。只陈述图中内容，不要推测。"
                                + (f"\n背景：{hint}" if hint else "")
                            ),
                        },
                    ],
                }
            ],
        }
        try:
            return self._post(payload).strip()
        except RuntimeError as e:
            log.warning("看图失败：%s", e)
            return ""
        finally:
            self._record_tokens(rid)


def describe_meta(meta: dict) -> str:
    """把一次调用的结束原因、用量写成一句人能看懂的话（写进日志）"""
    if not meta:
        return "无调用信息"
    u = meta.get("usage") or {}
    reasoning = (u.get("completion_tokens_details") or {}).get("reasoning_tokens")
    parts = [
        f"结束原因 {meta.get('finish_reason') or '未知'}",
        f"输出上限 {meta.get('max_tokens')}",
        f"实际输出 {u.get('completion_tokens', '?')} token" + (f"（其中思考 {reasoning}）" if reasoning else ""),
        f"思考 {meta.get('reasoning_chars', 0)} 字、正文 {meta.get('content_chars', 0)} 字",
        f"用时 {meta.get('seconds', '?')} 秒",
    ]
    return "，".join(parts)


def _strip_fence(text: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.S)


def salvage_list(text: str, key: str) -> list[dict]:
    """输出被截断时（如 {"results": [{...}, {...}, {"id": 8），取出已经写完整的对象"""
    t = _strip_fence(text)
    m = re.search(r'"%s"\s*:\s*\[' % re.escape(key), t)
    if m:
        pos = m.end()
    else:
        a = t.find("[")
        if a == -1:
            return []
        pos = a + 1
    dec = json.JSONDecoder()
    out: list[dict] = []
    while pos < len(t):
        while pos < len(t) and t[pos] in " \t\r\n,":
            pos += 1
        if pos >= len(t) or t[pos] != "{":
            break
        try:
            obj, pos = dec.raw_decode(t, pos)
        except json.JSONDecodeError:
            break
        if isinstance(obj, dict):
            out.append(obj)
    return out


def parse_json(text: str):
    """尽量从模型输出中解析 JSON"""
    if text is None:
        raise ValueError("空输出")
    t = _strip_fence(text)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    for open_c, close_c in (("{", "}"), ("[", "]")):
        a, b = t.find(open_c), t.rfind(close_c)
        if a != -1 and b > a:
            try:
                return json.loads(t[a : b + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError(f"无法解析 JSON：{t[:200]}")


class XAI:
    """方案 A：程序直接用 xAI Responses API + x_search 搜 X"""

    def __init__(self, cfg, db):
        x = cfg.section("x")
        self.key = x.get("xai_api_key", "")
        self.model = x.get("xai_model", "grok-4.7")
        self.db = db

    def search(self, prompt: str, from_iso: str | None = None, handles: list[str] | None = None) -> str:
        if not self.key:
            raise RuntimeError("未配置 xAI API key")
        tool: dict = {"type": "x_search"}
        if from_iso:
            tool["from_date"] = from_iso[:10]
        if handles:
            tool["allowed_x_handles"] = [h.lstrip("@") for h in handles][:10]
        self.db.bump_usage("grok")
        r = requests.post(
            "https://api.x.ai/v1/responses",
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
            json={"model": self.model, "input": [{"role": "user", "content": prompt}], "tools": [tool]},
            timeout=240,
        )
        r.raise_for_status()
        data = r.json()
        if isinstance(data.get("output_text"), str):
            return data["output_text"]
        parts = []
        for o in data.get("output", []):
            for c in o.get("content", []) or []:
                if c.get("type") in ("output_text", "text") and c.get("text"):
                    parts.append(c["text"])
        return "\n".join(parts)


class AIRouter:
    """AI 调度员：每个环节按「AI 切换台」里设的顺序依次尝试（通用 API / 反重力 / Grok / Devin），
    前一家额度用完、未登录、手动停用或连续出错，就自动交给下一家；恢复后自动切回首选。
    设置存在数据库里（见 aiswitch.py），页面上一改，下一次调用就生效。
    对外的用法和 Kimi 一样（chat / chat_json / describe_image），调用时可以多传 task=环节。"""

    def __init__(self, cfg, db, kimi: Kimi):
        from . import agy, grok_cli
        self._agy = agy
        self._grok = grok_cli
        self.cfg, self.db, self.kimi = cfg, db, kimi
        a = cfg.section("antigravity") if hasattr(cfg, "section") else {}
        a = a or {}
        self.enabled = bool(a.get("enabled", False))  # 可选：谷歌 Antigravity 本地命令行后端
        self.judge_effort = a.get("judge_effort", "medium")
        self.report_effort = a.get("report_effort", "medium")
        self.timeout = int(a.get("timeout_seconds", 300))
        self.notify = None  # 由调度器设置：某家 AI 暂停时推一条【系统】通知
        self._lock = threading.Lock()
        self._fails = {}
        self._tl = threading.local()
        try:  # 记录每次调用属于哪个环节，切换台按环节统计
            self.db.x("ALTER TABLE calls ADD COLUMN task TEXT")
        except Exception:  # noqa: BLE001
            pass

    _OWN = {"_agy", "_grok", "cfg", "db", "kimi", "enabled", "judge_effort", "report_effort", "timeout", "notify",
            "_lock", "_fails", "_tl"}

    def __getattr__(self, name):  # 其余属性（per_5h、used_5h 等）沿用 Kimi
        if name == "kimi":
            raise AttributeError(name)
        return getattr(self.kimi, name)

    def __setattr__(self, name, value):
        if name in self._OWN:
            object.__setattr__(self, name, value)
        else:
            setattr(self.kimi, name, value)

    # ---------- 设置和状态 ----------
    def _settings(self) -> dict:
        from . import aiswitch
        return aiswitch.load(self.db)

    @staticmethod
    def task_of(purpose: str, task: str | None) -> str:
        return task or ("judge" if purpose == "judge" else "report")

    @property
    def blocked_until(self) -> float:  # 兼容旧代码：反重力自动暂停到什么时候
        return float(self.db.get_state("agy_blocked_until") or 0)

    def agy_ok(self) -> bool:
        return self.enabled and self._agy.AGY.exists() and time.time() >= self.blocked_until

    def usable(self, prov: str, purpose: str = "judge", s: dict | None = None) -> tuple[bool, str]:
        from . import aiswitch, devin
        from .timeutil import now_bj
        s = s or self._settings()
        if aiswitch.is_paused(s, prov):
            return False, "手动停用"
        if prov == "agy":
            if not self.enabled:
                return False, "没有启用（config.toml 的 [antigravity] enabled）"
            if not self.agy_ok():
                return False, self.db.get_state("agy_block_reason") or "反重力暂停或未安装"
            return True, ""
        if prov == "kimi":
            if not self.kimi.available:
                return False, f"未配置 {self.kimi.label} 的密钥"
            why = self.kimi.block_reason(purpose)
            return (not why), why
        if prov == "grok":
            if not self.cfg.get("grok_cli", "enabled", False):
                return False, "没有启用（config.toml 的 [grok_cli] enabled）"
            if not self._grok.find() or self.db.get_state("grok_status") != "可用":
                return False, "Grok 命令行不可用"
            if time.time() < float(self.db.get_state("grok_blocked_until") or 0):
                return False, self.db.get_state("grok_block_reason") or "Grok 暂停"
            cap = int(s["caps"].get("grok", aiswitch.DEFAULT_CAPS["grok"]))
            if aiswitch.count_today(self.db, "grok") >= cap:
                return False, f"Grok 今天已到每日上限 {cap} 次"
            return True, ""
        if prov == "devin":
            if not devin.available(self.cfg, self.db):
                return False, "Devin 不可用或暂停"
            cap = int(s["caps"].get("devin", aiswitch.DEFAULT_CAPS["devin"]))
            if int(self.db.get_state(f"devin_calls:{now_bj():%Y-%m-%d}") or 0) >= cap:
                return False, f"Devin 今天已到每日上限 {cap} 次"
            return True, ""
        return False, "不认识的 AI"

    def first_usable(self, task: str, purpose: str = "judge") -> str | None:
        s = self._settings()
        for p in s["chains"].get(task, []):
            if self.usable(p, purpose, s)[0]:
                return p
        return None

    # 判断线据此调整打包量和节奏：首选能用的是 Kimi 才受 Kimi 的额度管家约束
    @property
    def provider(self) -> str:
        p = self.first_usable("judge")
        return {"agy": "antigravity"}.get(p, p or "无可用 AI")

    @property
    def model(self) -> str:
        from . import aiswitch
        p = self.first_usable("judge")
        if p == "kimi":
            return self.kimi.model
        return aiswitch.model_for(self._settings(), "judge", p or "") or (p or "")

    @property
    def available(self) -> bool:
        return self.first_usable("judge") is not None or self.first_usable("report", "report") is not None

    def pressure(self) -> float:
        return self.kimi.pressure() if self.first_usable("judge") == "kimi" else 0.0

    def remaining(self, purpose: str = "judge") -> int:
        p = self.first_usable(self.task_of(purpose, None), purpose)
        if p is None:
            return 0
        return self.kimi.remaining(purpose) if p == "kimi" else 999

    def block_reason(self, purpose: str = "judge") -> str:
        task = self.task_of(purpose, None)
        if self.first_usable(task, purpose) is not None:
            return ""
        return self._all_down(task, purpose)

    def _all_down(self, task: str, purpose: str) -> str:
        from . import aiswitch
        s = self._settings()
        parts = [f"{aiswitch.PROVIDERS[p]['name']}（{self.usable(p, purpose, s)[1]}）" for p in s["chains"].get(task, [])]
        return "这个环节设置的 AI 暂时都用不了：" + "；".join(parts)

    def last_meta(self) -> dict:
        return dict(getattr(self._tl, "meta", None) or {})

    # ---------- 暂停某一家 ----------
    def _block(self, prov: str, seconds: int, why: str):
        from . import aiswitch
        from .timeutil import fmt
        until = time.time() + seconds
        with self._lock:
            already = time.time() < float(self.db.get_state(f"{prov}_blocked_until") or 0)
            self.db.set_state(f"{prov}_blocked_until", until)
            self.db.set_state(f"{prov}_block_reason", why[:200])
        name = aiswitch.PROVIDERS[prov]["full"]
        log.warning("%s 暂停 %d 分钟，改由下一家接手：%s", name, seconds // 60, why[:200])
        if not already and self.notify:
            try:
                self.notify(f"{prov}_blocked",
                            f"{name}暂时用不了（{why[:80]}）。用到它的环节已按 AI 切换台里的顺序自动交给下一家，"
                            f"北京时间 {fmt(int(until), '%m-%d %H:%M')} 自动切回。"
                            f"想马上换别家，打开桌面上的「AI切换台」点一下就行。")
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _quota_wait(err: str) -> int | None:
        """从错误信息里认出"额度用完"，并尽量读出要等多久（秒）"""
        e = err.lower()
        if not any(k in e for k in ("quota", "exhausted", "rate limit", "ratelimit", "429", "limit reached",
                                    "resource_exhausted", "capacity", "额度", "usage limit", "credit", "insufficient")):
            return None
        m = re.search(r"(\d+)\s*h(?:ours?)?\s*(\d+)?\s*m?", e)
        if m:
            h = int(m.group(1)); mi = int(m.group(2) or 0)
            return max(1800, h * 3600 + mi * 60)
        m = re.search(r"(\d+)\s*min", e)
        if m:
            return max(1800, int(m.group(1)) * 60)
        return 3600

    def _fail(self, prov: str, err: str, login_hint: str):
        wait = self._quota_wait(err)
        e = err.lower()
        if any(k in e for k in ("authentication required", "not authenticated", "not logged in", "please log in",
                                "grok login", "unauthorized")) or re.search(r"\b401\b", e):
            self._block(prov, 6 * 3600, f"登录过期，需要重新登录一次（{login_hint}）")
        elif wait:
            self._block(prov, wait, "额度用完：" + err[:120])
        else:
            n = self._fails.get(prov, 0) + 1
            self._fails[prov] = n
            log.warning("%s 调用失败（第 %d 次）：%s", prov, n, err[:300])
            if n >= 3:
                self._fails[prov] = 0
                self._block(prov, 15 * 60, "连续出错：" + err[:120])

    def _rec(self, kind: str, task: str, tokens) -> None:
        try:
            self.db.x("INSERT INTO calls(ts,kind,tokens,task) VALUES(?,?,?,?)", (int(time.time()), kind, tokens, task))
        except Exception:  # noqa: BLE001
            self.db.x("INSERT INTO calls(ts,kind,tokens) VALUES(?,?,?)", (int(time.time()), kind, tokens))

    def _tag_kimi(self, task: str):
        """Kimi 自己记账，这里补上环节"""
        try:
            self.db.x("UPDATE calls SET task=? WHERE rowid=(SELECT MAX(rowid) FROM calls WHERE kind IN ('kimi','vision'))",
                      (task,))
        except Exception:  # noqa: BLE001
            pass

    def _done(self, task: str, prov: str, model: str, ok: bool, err: str = ""):
        from .timeutil import now_bj
        try:
            self.db.set_state(f"ai_last:{task}", {"prov": prov, "model": model, "ok": ok, "t": now_bj().strftime("%m-%d %H:%M"),
                                                   "err": err[:120]})
        except Exception:  # noqa: BLE001
            pass

    # ---------- 各家的单次调用：成功返回文本，失败返回 None ----------
    def _call_text(self, prov: str, task: str, system: str, user: str, purpose: str, s: dict) -> str | None:
        from . import aiswitch
        model = aiswitch.model_for(s, task, prov)
        prompt = f"【系统指令】\n{system}\n\n【任务】\n{user}"
        if prov == "agy":
            model = model or ("gemini-4-hydrogen" if purpose == "judge" else "gemini-4-neon")
            effort = None if re.search(r"-(low|medium|high|xhigh)$", model) else (
                self.judge_effort if purpose == "judge" else self.report_effort)
            r = self._agy.run(self.cfg.data_dir, prompt, model=model, effort=effort,
                              timeout=600 if task in ("fii_open", "fii_close") else self.timeout)
            u = r.get("usage") or {}
            self._rec("agy", task, u.get("total_tokens"))
            self._tl.meta = {"provider": "反重力", "model": model, "usage": u, "seconds": r.get("seconds"),
                             "finish_reason": "stop" if r.get("ok") else "error"}
            if r.get("ok") and (r.get("response") or "").strip():
                self._fails["agy"] = 0
                self._done(task, prov, model, True)
                return r["response"]
            err = r.get("error") or r.get("status") or "空回答"
            self._fail("agy", err, "双击 安装反重力.command")
            self._done(task, prov, model, False, err)
            return None
        if prov == "grok":
            r = self._grok.run(self.cfg.data_dir, prompt, model=model or None, db=self.db,
                               timeout=600 if task in ("fii_open", "fii_close") else self.timeout)
            u = r.get("usage") or {}
            self._rec("grok", task, u.get("total_tokens"))
            self._tl.meta = {"provider": "Grok", "model": model or "grok 默认模型", "usage": u, "seconds": r.get("seconds"),
                             "finish_reason": "stop" if r.get("ok") else "error"}
            if r.get("ok"):
                self._fails["grok"] = 0
                self._done(task, prov, model or "默认", True)
                return r["response"]
            err = r.get("error") or "空回答"
            self._fail("grok", err, "在终端运行 grok login")
            self._done(task, prov, model or "默认", False, err)
            return None
        if prov == "devin":
            from . import devin
            from .timeutil import now_bj
            key = f"devin_calls:{now_bj():%Y-%m-%d}"
            self.db.set_state(key, int(self.db.get_state(key) or 0) + 1)
            dm = self.db.get_state("devin_model") or None
            r = devin.run(self.cfg, prompt, model=dm, timeout=int(self.cfg.get("devin", "timeout_seconds", 600)))
            self._rec(f"devin:{task}", task, None)
            self._tl.meta = {"provider": "Devin", "model": dm or "默认模型", "seconds": r.get("seconds")}
            if r.get("ok"):
                self._done(task, prov, dm or "默认", True)
                return r["response"]
            err = r.get("error") or ""
            if self._quota_wait(err):
                self._block("devin", 12 * 3600, "额度用完：" + err[:100])
            else:
                log.warning("Devin 调用失败：%s", err[:300])
            self._done(task, prov, dm or "默认", False, err)
            return None
        return None

    def _order(self, task: str, purpose: str) -> tuple[list[str], dict]:
        s = self._settings()
        chain = s["chains"].get(task) or ["agy", "kimi"]
        return chain, s

    def chat(self, system: str, user: str, max_tokens: int = 4000, purpose: str = "judge", task: str | None = None,
             **kw) -> str:
        task = self.task_of(purpose, task)
        chain, s = self._order(task, purpose)
        last_exc: Exception | None = None
        for prov in chain:
            ok, why = self.usable(prov, purpose, s)
            if not ok:
                continue
            if prov == "kimi":
                try:
                    self._tl.meta = {}
                    res = self.kimi.chat(system, user, max_tokens=max_tokens, purpose=purpose, **kw)
                    self._tag_kimi(task)
                    self._tl.meta = dict(self.kimi.last_meta(), provider=self.kimi.label, model=self.kimi.model)
                    self._done(task, "kimi", self.kimi.model, True)
                    return res
                except ContentFiltered:
                    self._tag_kimi(task)
                    raise
                except Exception as e:  # noqa: BLE001
                    self._tag_kimi(task)
                    self._done(task, "kimi", self.kimi.model, False, str(e))
                    last_exc = e
                    continue
            out = self._call_text(prov, task, system, user, purpose, s)
            if out is not None:
                return out
        if isinstance(last_exc, BudgetExceeded) or last_exc is None:
            raise BudgetExceeded(self._all_down(task, purpose) if last_exc is None else str(last_exc))
        raise last_exc

    def chat_json(self, system: str, user: str, max_tokens: int = 8000, purpose: str = "judge",
                  partial_key: str | None = None, task: str | None = None):
        task = self.task_of(purpose, task)
        chain, s = self._order(task, purpose)
        prompt = user + "\n\n只输出 JSON，不要任何其他文字。"
        last_exc: Exception | None = None
        for prov in chain:
            ok, why = self.usable(prov, purpose, s)
            if not ok:
                continue
            if prov == "kimi":
                try:
                    res = self.kimi.chat_json(system, user, max_tokens=max_tokens, purpose=purpose,
                                              partial_key=partial_key)
                    self._tag_kimi(task)
                    self._tl.meta = dict(self.kimi.last_meta(), provider=self.kimi.label, model=self.kimi.model)
                    self._done(task, "kimi", self.kimi.model, True)
                    return res
                except ContentFiltered:
                    self._tag_kimi(task)
                    raise
                except Exception as e:  # noqa: BLE001
                    self._tag_kimi(task)
                    self._done(task, "kimi", self.kimi.model, False, str(e))
                    last_exc = e
                    continue
            for attempt in range(2):
                out = self._call_text(prov, task, system, prompt, purpose, s)
                if out is None:
                    break
                try:
                    return parse_json(out)
                except ValueError:
                    if partial_key:
                        items = salvage_list(out, partial_key)
                        if items:
                            return {partial_key: items, "_partial": True}
                    log.warning("%s 输出不是合法 JSON（第 %d 次）", prov, attempt + 1)
                    self._done(task, prov, "", False, "输出不是合法 JSON")
        if isinstance(last_exc, BudgetExceeded) or last_exc is None:
            raise BudgetExceeded(self._all_down(task, purpose) if last_exc is None else str(last_exc))
        raise last_exc

    def describe_image(self, data_url: str, hint: str = "") -> str:
        s = self._settings()
        if "kimi" not in s["chains"].get("vision", ["kimi"]) or not self.usable("kimi", "judge", s)[0]:
            return ""
        out = self.kimi.describe_image(data_url, hint)
        self._tag_kimi("vision")
        return out

    def analyze(self, system: str, user: str, task: str) -> tuple[str, str]:
        """重要分析（开盘初稿、收盘分析）：返回 (正文, 由谁写的)"""
        text = self.chat(system, user, max_tokens=6000, purpose="report", task=task)
        m = self.last_meta()
        return text, f"{m.get('provider', 'AI')} · {m.get('model', '')}".strip(" ·")
