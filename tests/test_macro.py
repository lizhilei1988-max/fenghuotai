"""大盘级重大事件：国常会/国家队这类消息即使与工业富联无直接关系，也要第一时间推送，并出专报"""
import json, re, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
from tests._cfg import make_config, use_legacy_chains  # noqa: E402
make_config(TMP, legacy=True)
from monitor import llm
REPLY = {}
SPECIAL_CALLS = []
def fake_post(self, payload):
    user = payload["messages"][-1]["content"]
    if "逐条判断" in user:
        data = json.loads(user.split("\n", 1)[1].split("\n\n只输出 JSON")[0])
        return json.dumps({"results": [dict(REPLY[m["内容"]], id=m["id"]) for m in data["待判断消息"]]}, ensure_ascii=False)
    if "【专报】" in user:
        SPECIAL_CALLS.append(user)
        return "【专报】国常会稳市\n一句话：最高层表态托底。"
    return "OK"
llm.Kimi._post = fake_post
from monitor.scheduler import Scheduler
from monitor.timeutil import TRADING, AFTER, ts
from monitor.collectors.base import Collector
s = Scheduler(TMP / "config.toml"); db = s.ctx.db; c = Collector(s.ctx)
use_legacy_chains(s.ctx.db)
P = []
def check(cond, name): print(("✅ " if cond else "❌ ") + name); P.append(bool(cond))
now = ts()
def add(sid, text, t, src="feishu", **r):
    base = dict(level="blue", credibility="A", impact="利好", summary=text[:20], reason="属宏观政策，对工业富联无直接影响", detail="要点")
    base.update(r); REPLY[text] = base
    return c.save({"source": src, "source_id": sid, "channel": "财经快讯(大A)", "ts": t, "text": text})
# 1. 复现 11-27：Kimi 把 A 级国常会消息判成蓝色（理由"对工业富联无直接影响"）
add("g1", "李强主持召开国务院常务会议，研究持续深化资本市场投融资综合改革", now - 60, event_title="国常会研究资本市场改革")
check(db.one("SELECT priority FROM items WHERE source_id='g1'")["priority"] == 1, "国常会消息优先判断（不再排队等 3 分钟）")
s.judge.run()
ev = db.one("SELECT * FROM events WHERE title LIKE '国常会%'")
check(ev["level"] == "yellow" and ev["macro"] == 1, "A 级国常会消息至少标黄，并标记为大盘级事件")
s.pusher.dispatch(AFTER)  # 非交易时段也要第一时间推
p = db.one("SELECT title FROM pushes WHERE kind='yellow'")
check(p is not None and "大盘｜" in p["title"], "非交易时段也立即单推，标题标明【大盘】")
# 2. 同一事件的汇总转发被标为 old_news：不能把整件事拖成旧闻
add("g2", "早间要闻汇总：国常会稳市", now, event_ref=ev["id"], old_news=True)
s.judge.run()
check(db.one("SELECT stale FROM events WHERE id=?", (ev["id"],))["stale"] == 0, "当天的汇总转发不会把事件标成旧闻")
# 3. 升级为红 + 专报
add("g3", "国常会：加力发挥“国家队”稳市作用，进一步优化中央汇金公司的类“平准基金”功能", now, event_ref=ev["id"],
    level="red", macro=True, special=True, reason="最高层托底，提振整体风险偏好→成长科技板块→工业富联")
s.judge.run(); s.pusher.dispatch(AFTER)
r = db.one("SELECT title, content FROM pushes WHERE kind='red'")
check(r is not None and "升级为红" in r["title"] and "专报" in r["content"], "升级为红立即推送，并预告专报")
check(s.reporter.special_due() == 0, "推送后先等几分钟，不马上写专报（等全文和盘面反应）")
db.x("UPDATE events SET pushed_at=? WHERE id=?", (now - 600, ev["id"]))
check(s.reporter.special_due() == 1 and db.one("SELECT COUNT(*) n FROM pushes WHERE kind='report_special'")["n"] == 1, "几分钟后推送专报")
check(s.reporter.special_due() == 0, "专报只出一次")
check("国家队" in SPECIAL_CALLS[0] and "最新行情" in SPECIAL_CALLS[0], "专报数据包含原文和行情")
# 4. 群友情绪化解读（D 级）不会被抬成黄色
add("g4", "群友：这次用词不一般，国家队要进场了，悲观没意义了", now, credibility="D", level="grey", event_title="群友解读")
s.judge.run()
check(db.one("SELECT level FROM items WHERE source_id='g4'")["level"] == "grey", "D 级群友情绪发言不会被关键词抬级")
print(f"\n通过 {sum(P)}/{len(P)}")
