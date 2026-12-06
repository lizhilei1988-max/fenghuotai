"""内容审核拒绝：只跳过问题消息，其余照常判断，不再反复重发耗额度"""
import json, re, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
from tests._cfg import make_config, use_legacy_chains  # noqa: E402
make_config(TMP, legacy=True)
import requests
from monitor import llm
HTTP = []
class R:
    def __init__(s, code, body): s.status_code, s.text, s._b = code, json.dumps(body, ensure_ascii=False), body
    def json(s): return s._b
def fake_post(url, headers=None, json=None, timeout=None):
    user = json["messages"][-1]["content"]
    HTTP.append(user)
    if "敏感词X" in user:
        return R(400, {"error": {"code": 400, "type": "content_filter", "innererror": {"content_filter_result": {"500": {"filtered": True, "ref": "敏感词X"}}}}})
    data = __import__("json").loads(user.split("\n", 1)[1].split("\n\n只输出 JSON")[0])
    res = [dict(id=m["id"], level="blue", credibility="B", impact="中性", summary=m["内容"][:10], reason="r", event_title=m["内容"][:10]) for m in data["待判断消息"]]
    return R(200, {"choices": [{"message": {"content": __import__("json").dumps({"results": res}, ensure_ascii=False)}, "finish_reason": "stop"}]})
llm.requests.post = fake_post
from monitor.scheduler import Scheduler
from monitor.timeutil import ts
from monitor.collectors.base import Collector
s = Scheduler(TMP / "config.toml"); db = s.ctx.db; c = Collector(s.ctx)
use_legacy_chains(s.ctx.db)
P = []
def check(cond, name): print(("✅ " if cond else "❌ ") + name); P.append(bool(cond))
now = ts()
for i in range(20):
    c.save({"source": "x", "source_id": f"n{i}", "channel": "X", "ts": now - i * 10, "text": f"普通消息{i}号 内容"})
c.save({"source": "x", "source_id": "bad", "channel": "X", "ts": now - 55, "text": "无关内容 敏感词X 宣传"})
n = s.judge.run()
bad = db.one("SELECT stage, level FROM items WHERE source_id='bad'")
check(bad["stage"] == "judged" and bad["level"] == "grey", "触发审核的那条被找出来并跳过")
check(db.one("SELECT COUNT(*) n FROM items WHERE stage='new'")["n"] == 0, "其余 20 条全部正常判断完")
calls = db.one("SELECT COUNT(*) n FROM calls")["n"]
check(calls <= 12, f"整批只用了 {calls} 次 Kimi 调用（以前会每分钟重发、无限消耗）")
before = len(HTTP); s.judge.run()
check(len(HTTP) == before, "下一轮不再重发这条问题消息")
# 积压时新消息优先
for i in range(60):
    c.save({"source": "feishu", "source_id": f"o{i}", "channel": "群", "ts": now - 30000 - i, "text": f"老消息{i}"})
c.save({"source": "feishu", "source_id": "fresh", "channel": "群", "ts": now, "text": "最新消息"})
s.ctx.cfg.raw.setdefault("kimi", {})["batch_size"] = 10
s.judge.run(max_batches=1)
check(db.one("SELECT stage FROM items WHERE source_id='fresh'")["stage"] == "judged", "有积压时先判最新的消息")
print(f"\n通过 {sum(P)}/{len(P)}")
# 屏蔽宣传内容（只针对 Grok 送来的 X / 科技新闻）
r1 = c.save({"source": "x", "source_id": "mh", "channel": "X", "author": "@mh_acct", "ts": now, "text": "【明慧网二零二六年】某地……"})
check(r1 is None and db.one("SELECT COUNT(*) n FROM items WHERE source_id='mh'")["n"] == 0, "X 上明慧网一类内容入库前直接丢弃")
r1b = c.save({"source": "x", "source_id": "mh2", "channel": "X", "author": "@MH_acct", "ts": now, "text": "Today's weather is nice"})
check(r1b is None, "该账号已被拉黑，之后发的帖子也一律丢弃")
r1c = c.save({"source": "x", "source_id": "et", "channel": "X", "author": "@other", "ts": now, "text": "Breaking via The Epoch Times: ..."})
check(r1c is None, "英文宣传媒体（Epoch Times）同样屏蔽")
db.x("INSERT INTO items(source,source_id,channel,author,ts,text,stage,priority,created_at) VALUES('x','old_mh','X','@a2',?,'大紀元报道……','new',0,?)", (now, now))
before = len(HTTP); s.judge.run()
check(db.one("SELECT stage FROM items WHERE source_id='old_mh'")["stage"] == "skipped" and not any("大紀元" in u for u in HTTP), "库里已有的同类 X 消息被剔除，不交给 Kimi")
r2 = c.save({"source": "feishu", "source_id": "ok1", "channel": "群", "ts": now, "text": "张明慧分析师：看中国经济复苏，AI大纪元开启，工业富联受益"})
check(r2 is not None, "飞书群消息不做这项过滤")
r3 = c.save({"source": "x", "source_id": "ok2", "channel": "X", "author": "@nvidia", "ts": now, "text": "NVIDIA announces new Blackwell Ultra systems with Foxconn"})
check(r3 is not None, "正常的 X 财经消息照常收录")
print(f"\n通过 {sum(P)}/{len(P)}")
