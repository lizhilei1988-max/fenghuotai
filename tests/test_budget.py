"""Kimi 额度：被官方限流时说清原因；记住限流时的 token 用量，以后提前放慢"""
import json, re, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
from tests._cfg import make_config, use_legacy_chains  # noqa: E402
make_config(TMP, legacy=True)
from monitor import llm
MODE = {"429": False}
class R:
    def __init__(s, code, body): s.status_code, s._b, s.text = code, body, json.dumps(body)
    def json(s): return s._b
def fake_post(url, headers=None, json=None, timeout=None):
    if MODE["429"]:
        return R(429, {"error": {"message": "You've reached your 5-hour usage limit."}})
    return R(200, {"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}], "usage": {"total_tokens": 40000}})
llm.requests.post = fake_post
from monitor.scheduler import Scheduler
s = Scheduler(TMP / "config.toml"); db = s.ctx.db; k = s.ctx.kimi
use_legacy_chains(s.ctx.db)
P = []
def check(cond, name): print(("✅ " if cond else "❌ ") + name); P.append(bool(cond))
for _ in range(10):
    k.chat("sys", "hi")
check(k.tokens_5h() == 400000, "每次调用的 token 用量都记下来了")
MODE["429"] = True
try:
    k.chat("sys", "hi"); raised = ""
except llm.BudgetExceeded as e:
    raised = str(e)
check("官方" in raised and "429" in raised, "被 Kimi 官方限流时，原因写明是官方限制（不再误写成本系统上限）")
check(k.token_limit() == 400000, "记住了限流时近 5 小时用了多少 token")
try:
    k.chat("sys", "hi"); again = ""
except llm.BudgetExceeded as e:
    again = str(e)
check("官方" in again, "暂停期间再调用，原因仍然是官方限流")
db.set_state("kimi_budget_reason", again)
check("不是误报" in s.health._kimi_text() and "调高 requests_per_5h" not in s.health._kimi_text(), "报警文字说明是官方限制，不再建议去调本系统上限")
# 暂停结束：用量已经超过限额的 80%，主动放慢
MODE["429"] = False
k.rate_limited_until = 0; db.set_state("kimi_rate_limited_until", 0)
try:
    k.chat("sys", "hi"); slow = ""
except llm.BudgetExceeded as e:
    slow = str(e)
check("主动放慢" in slow, "用量接近上次限流的水平时，系统主动放慢，不再撞线")
db.x("UPDATE calls SET ts=ts-6*3600 WHERE rowid IN (SELECT rowid FROM calls ORDER BY rowid LIMIT 2)")
check(k.remaining("judge") == 0 and k.remaining("report") > 0, "用到 80% 时判断先停，报告仍可使用预留的余量")
# 5 小时窗口滑过后恢复
db.x("UPDATE calls SET ts=ts-6*3600")
check(k.remaining("judge") > 0 and k.pressure() < 0.1, "旧用量滑出 5 小时窗口后自动恢复")
print(f"\n通过 {sum(P)}/{len(P)}")
