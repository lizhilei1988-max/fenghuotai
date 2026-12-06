"""AI 切换台：按环节切换首选、兜底顺序、手动停用、每日上限、Grok / Devin 接入"""
import json, re, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
from tests._cfg import make_config, use_legacy_chains  # noqa: E402
make_config(TMP, legacy=True)
from monitor import agy, llm, grok_cli, devin, aiswitch
fake_bin = TMP / "agy"; fake_bin.write_text("#!/bin/sh\n"); agy.AGY = fake_bin
CALLS = []
MODE = {"agy": "ok", "grok": "ok", "devin": "ok"}
def fake_agy(data_dir, prompt, model=None, effort=None, agent=None, timeout=0, **k):
    CALLS.append(("agy", model))
    if MODE["agy"] == "quota":
        return {"ok": False, "error": "RESOURCE_EXHAUSTED quota reset after 2h", "usage": {}}
    return {"ok": True, "response": '{"results":[{"id":1,"level":"blue"}]}' if "只输出 JSON" in prompt else "反重力", "usage": {"total_tokens": 100}}
def fake_grok(data_dir, prompt, model=None, timeout=0, db=None, extra=None):
    CALLS.append(("grok", model))
    if MODE["grok"] == "quota":
        return {"ok": False, "error": "Error: usage limit reached for your plan", "usage": {}}
    return {"ok": True, "response": '{"results":[{"id":1,"level":"red"}]}' if "只输出 JSON" in prompt else "Grok", "usage": {"total_tokens": 200}}
def fake_devin(cfg, prompt, model=None, timeout=0):
    CALLS.append(("devin", model))
    if MODE["devin"] == "quota":
        return {"ok": False, "error": "insufficient credits"}
    return {"ok": True, "response": "Devin 的分析"}
agy.run = fake_agy; grok_cli.run = fake_grok; grok_cli.find = lambda: "/x/grok"; devin.run = fake_devin
def fake_post(self, payload):
    CALLS.append(("kimi", payload["model"]))
    return '{"results":[{"id":1,"level":"yellow"}]}' if "JSON" in payload["messages"][-1]["content"] else "Kimi"
llm.Kimi._post = fake_post
from monitor.scheduler import Scheduler
s = Scheduler(TMP / "config.toml"); db = s.ctx.db; ai = s.ctx.kimi
use_legacy_chains(s.ctx.db)
db.set_state("grok_status", "可用"); db.set_state("devin_status", "可用"); db.set_state("devin_model", "claude-fable-5-2")
NOTES = []; ai.notify = lambda k, t: NOTES.append(t)
P = []
def check(cond, name): print(("✅ " if cond else "❌ ") + name); P.append(bool(cond))
def last(): return CALLS[-1]

# 默认分工
check(ai.chat("s", "u") == "反重力" and last() == ("agy", "gemini-4-hydrogen"), "默认：逐条判断走反重力 Hydrogen")
ai.chat("s", "u", purpose="report"); check(last() == ("agy", "gemini-4-neon"), "默认：报告走反重力 Neon")
ai.chat("s", "u", purpose="report", task="deep"); check(last() == ("agy", "gemini-4-neon"), "红色深度分析走反重力 Neon")
t, who = devin.analyze(s.ctx, "s", "u", "open"); check(last() == ("agy", "claude-opus-5-5-high") and "Claude Opus" not in who or "claude-opus" in who, f"开盘初稿走反重力 Claude Opus 5.5（{who}）")
t, who = devin.analyze(s.ctx, "s", "u", "close"); check(t == "Devin 的分析" and "Devin" in who, f"收盘分析走 Devin（{who}）")

# 一键切换：逐条判断改成 Grok 首选
aiswitch.apply(db, {"action": "primary", "task": "judge", "provider": "grok"})
check(ai.chat_json("s", "u")["results"][0]["level"] == "red" and last()[0] == "grok", "一键切到 Grok：马上生效，不用重启")
check(aiswitch.load(db)["chains"]["judge"] == ["grok", "agy", "kimi"], "原来的首选自动变成兜底")
ai.chat("s", "u", purpose="report"); check(last()[0] == "agy", "只影响这个环节，报告还是反重力")
check(db.one("SELECT task FROM calls WHERE kind='grok' ORDER BY rowid DESC LIMIT 1")["task"] == "judge", "调用按环节记账")

# Grok 额度用完：自动接下一家 + 通知
MODE["grok"] = "quota"; NOTES.clear()
check(ai.chat("s", "u") == "反重力", "Grok 额度用完：自动交给下一家（反重力）")
check(NOTES and "Grok" in NOTES[0] and "下一家" in NOTES[0], "并推一条【系统】通知")
n = len(CALLS); ai.chat("s", "u"); check(CALLS[n][0] == "agy", "暂停期间直接跳过 Grok")
aiswitch.apply(db, {"action": "resume", "provider": "grok"}); MODE["grok"] = "ok"
ai.chat("s", "u"); check(last()[0] == "grok", "点「恢复」后马上重新用 Grok")

# 手动停用反重力：所有用它的环节都跳到下一家
aiswitch.apply(db, {"action": "pause", "provider": "agy"})
ai.chat("s", "u", purpose="report"); check(last()[0] == "grok", "手动停用反重力：报告自动改用下一家 Grok")
check(ai.pressure() == 0.0, "逐条判断首选是 Grok 时，不受 Kimi 额度管家限制")
aiswitch.apply(db, {"action": "primary", "task": "judge", "provider": "kimi"})
check(ai.provider == "kimi", "逐条判断改成 Kimi 首选后，判断线按 Kimi 的额度节奏走")
aiswitch.apply(db, {"action": "resume", "provider": "agy"})

# 每日上限
aiswitch.apply(db, {"action": "cap", "provider": "grok", "n": 0})
aiswitch.apply(db, {"action": "primary", "task": "judge", "provider": "grok"})
ai.chat("s", "u"); check(last()[0] != "grok", "Grok 到了每日上限就不再用（保护搜 X 的额度）")
aiswitch.apply(db, {"action": "cap", "provider": "grok", "n": 150})

# Devin 每日上限 2 次
MODE["devin"] = "ok"
aiswitch.apply(db, {"action": "primary", "task": "fupan", "provider": "devin"})
ai.chat("s", "u", purpose="report", task="fupan"); check(last()[0] == "devin", "三图结论改成 Devin 首选：今天第 2 次，照用")
ai.chat("s", "u", purpose="report", task="fupan"); check(last()[0] != "devin", "Devin 今天用满 2 次后，自动改用下一家")

# 全部 AI 都用不了：抛 BudgetExceeded（消息先存着，不丢）
aiswitch.apply(db, {"action": "chain", "task": "judge", "chain": ["grok"]})
aiswitch.apply(db, {"action": "pause", "provider": "grok"})
try:
    ai.chat("s", "u"); ok = False
except llm.BudgetExceeded as e:
    ok = "都用不了" in str(e)
check(ok, "这个环节选的 AI 全都用不了：消息暂存，等恢复后补判")
check(ai.block_reason("judge") != "", "判断线能看到「暂时没 AI 可用」的原因")

# 看图：只有 Kimi
aiswitch.apply(db, {"action": "reset"})
check(aiswitch.load(db)["chains"]["judge"] == ["kimi", "agy", "grok"], "「恢复默认」回到默认分工：通用 API→反重力→Grok")
st = aiswitch.status(s.ctx.cfg, db)
check(len(st["tasks"]) == 7 and st["usage"]["providers"]["grok"]["today"]["calls"] > 0 and st["log"], "状态页数据齐全（环节、用量、操作记录）")
try:
    aiswitch.apply(db, {"action": "primary", "task": "judge", "provider": "devin"}); bad = False
except ValueError:
    bad = True
check(bad, "逐条判断不能选 Devin（额度太少，防误点）")
print(f"\n通过 {sum(P)}/{len(P)}")
