"""AI 调度员：平时用反重力（判断 Hydrogen、报告 Neon），用不了时自动交给 Kimi，恢复后切回"""
import json, re, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
from tests._cfg import make_config, use_legacy_chains  # noqa: E402
make_config(TMP, legacy=True)
from monitor import agy, llm
fake_bin = TMP / "agy"; fake_bin.write_text("#!/bin/sh\n"); agy.AGY = fake_bin
AGY_CALLS, KIMI_CALLS = [], []
MODE = {"agy": "ok"}
def fake_run(data_dir, prompt, model=None, effort=None, agent=None, timeout=0, **k):
    AGY_CALLS.append((model, effort, prompt))
    if MODE["agy"] == "quota":
        return {"ok": False, "error": "You have exhausted your capacity on this model. Your quota will reset after 3h20m", "usage": {}}
    if MODE["agy"] == "auth":
        return {"ok": False, "error": "error: authentication required", "usage": {}}
    if MODE["agy"] == "garbage":
        return {"ok": True, "response": "抱歉我不能", "usage": {"total_tokens": 5000}}
    if "只输出 JSON" in prompt:
        return {"ok": True, "response": '```json\n{"results":[{"id":1,"level":"blue"}]}\n```', "usage": {"total_tokens": 6000}}
    return {"ok": True, "response": "反重力的回答", "usage": {"total_tokens": 5000}}
agy.run = fake_run
def fake_post(self, payload):
    KIMI_CALLS.append(payload)
    return '{"results":[{"id":1,"level":"yellow"}]}' if "JSON" in payload["messages"][-1]["content"] else "Kimi 的回答"
llm.Kimi._post = fake_post
from monitor.scheduler import Scheduler
s = Scheduler(TMP / "config.toml"); db = s.ctx.db; ai = s.ctx.kimi
use_legacy_chains(s.ctx.db)
NOTES = []; ai.notify = lambda k, t: NOTES.append(t)
P = []
def check(cond, name): print(("✅ " if cond else "❌ ") + name); P.append(bool(cond))
check(ai.chat("sys", "hi") == "反重力的回答" and AGY_CALLS[-1][0] == "gemini-4-hydrogen", "平时判断交给反重力 Hydrogen")
ai.chat("sys", "写报告", purpose="report")
check(AGY_CALLS[-1][0] == "gemini-4-neon", "报告交给反重力 Neon")
check(ai.chat_json("sys", "判断")["results"][0]["level"] == "blue", "反重力输出的 JSON（带代码框）能正确解析")
check(not KIMI_CALLS, "正常情况下完全不用 Kimi")
check(db.one("SELECT COUNT(*) n FROM calls WHERE kind='agy'")["n"] == 3 and ai.kimi.used_5h() == 0, "反重力用量单独记账，不占 Kimi 额度")
MODE["agy"] = "quota"
check(ai.chat("sys", "hi") == "Kimi 的回答", "反重力额度用完：自动交给 Kimi")
check(len(NOTES) == 1 and "交给下一家" in NOTES[0], "切换时推一条通知")
n = len(AGY_CALLS); ai.chat("sys", "hi"); ai.chat("sys", "hi")
check(len(AGY_CALLS) == n and len(NOTES) == 1, "暂停期间不再反复尝试反重力，也不重复通知")
wait = ai.blocked_until - time.time()
check(3 * 3600 < wait < 3.5 * 3600, f"按反重力提示的恢复时间暂停（约 {wait/3600:.1f} 小时）")
MODE["agy"] = "ok"; db.set_state("agy_blocked_until", time.time() - 1)
check(ai.chat("sys", "hi") == "反重力的回答", "恢复时间到了自动切回反重力")
MODE["agy"] = "auth"; NOTES.clear()
ai.chat("sys", "hi")
check(NOTES and "重新登录" in NOTES[0], "登录过期：通知你重新登录，期间 Kimi 接手")
MODE["agy"] = "garbage"; db.set_state("agy_blocked_until", 0)
check(ai.chat_json("sys", "判断")["results"][0]["level"] == "yellow", "反重力答非所问：重试后交给 Kimi，不丢判断")
print(f"\n通过 {sum(P)}/{len(P)}")
