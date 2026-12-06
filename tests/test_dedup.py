"""去重与时效测试"""
import json, re, sys, tempfile, threading, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
from tests._cfg import make_config, use_legacy_chains  # noqa: E402
make_config(TMP, legacy=True)
from monitor import llm
REPLY = {}
def fake_post(self, payload):
    user = payload["messages"][-1]["content"]
    if "逐条判断" in user:
        data = json.loads(user.split("\n", 1)[1].split("\n\n只输出 JSON")[0])
        return json.dumps({"results": [dict(REPLY[m["内容"]], id=m["id"]) for m in data["待判断消息"]]}, ensure_ascii=False)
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
def add(sid, text, t, **r):
    REPLY[text] = dict(level="yellow", credibility="B", impact="利好", summary=text[:20], reason="理由", detail="要点", **r)
    c.save({"source": "feishu", "source_id": sid, "channel": "群A", "ts": t, "text": text})
# 1. 并发：两个线程同时 dispatch，同一事件只推一次
add("a1", "黄仁勋回归英伟达", now - 60, event_title="黄仁勋回归英伟达")
REPLY["黄仁勋回归英伟达"]["level"] = "red"
s.judge.run()
th = [threading.Thread(target=s.pusher.dispatch, args=(TRADING,)) for _ in range(4)]
[t.start() for t in th]; [t.join() for t in th]
check(db.one("SELECT COUNT(*) n FROM pushes WHERE kind='red'")["n"] == 1, "4 个线程同时推送，同一条红色只推 1 次")
# 2. 旧闻：过两天有人重提，标 old_news → 不再推
add("a2", "黄仁勋复任英伟达CEO（重提）", now, event_ref=None, event_title="黄仁勋复任英伟达CEO", old_news=True)
REPLY["黄仁勋复任英伟达CEO（重提）"]["level"] = "red"
s.judge.run(); s.pusher.dispatch(TRADING)
check(db.one("SELECT COUNT(*) n FROM pushes WHERE kind IN ('red','yellow')")["n"] == 1, "旧闻（old_news）不再即时推送")
# 3. 换个说法但相似：归并到原事件，不新推
add("a3", "黄仁勋回归英伟达！", now, event_title="黄仁勋回归英伟达公司")
s.judge.run(); s.pusher.dispatch(TRADING)
check(db.one("SELECT COUNT(*) n FROM pushes WHERE kind IN ('red','yellow','update')")["n"] == 1, "相似标题归并到原事件，不重复推")
# 4. 前一天收盘后的蓝色，第二天开盘不再打包推
add("b1", "收盘后蓝色消息", now - 18 * 3600, event_title="收盘后蓝色消息")
REPLY["收盘后蓝色消息"]["level"] = "blue"
s.judge.run(); s.pusher.dispatch(AFTER); s.pusher.dispatch(TRADING)
check(db.one("SELECT COUNT(*) n FROM pushes WHERE kind LIKE 'batch%'")["n"] == 0, "18 小时前的蓝色消息不会第二天再打包推送")
# 5. 盘中新鲜蓝色仍正常打包
add("b2", "盘中新鲜蓝色", now - 120, event_title="盘中新鲜蓝色")
REPLY["盘中新鲜蓝色"]["level"] = "blue"
s.judge.run(); s.pusher.dispatch(TRADING)
check(db.one("SELECT COUNT(*) n FROM pushes WHERE kind='batch_blue'")["n"] == 1, "盘中新鲜的蓝色消息仍正常打包推送")
# 6. 蓝→黄 小幅升级：不再重复单推
add("b3", "盘中新鲜蓝色（更多来源）", now - 60, event_title="盘中新鲜蓝色")
REPLY["盘中新鲜蓝色（更多来源）"]["level"] = "yellow"
before = db.one("SELECT COUNT(*) n FROM pushes")["n"]
s.judge.run(); s.pusher.dispatch(TRADING)
up = db.q("SELECT title FROM pushes WHERE kind='yellow'")
check(db.one("SELECT COUNT(*) n FROM pushes")["n"] == before + 1 and any("升级为黄" in r["title"] for r in up),
      "已打包推过的蓝色升为黄色：推 1 次，标【升级为黄】")
s.pusher.dispatch(TRADING)
check(db.one("SELECT COUNT(*) n FROM pushes")["n"] == before + 1, "升级只推一次，不重复")
# 7. 更新最多一次，且仅在传闻被证实时
add("c1", "传闻：大单落地", now - 3000, event_title="大单落地传闻")
REPLY["传闻：大单落地"].update(credibility="D")
s.judge.run(); s.pusher.dispatch(TRADING)
db.x("UPDATE events SET pushed_at=? WHERE title LIKE '大单落地%'", (now - 3600,))
add("c2", "官方：大单落地确认", now, event_title="大单落地传闻")
REPLY["官方：大单落地确认"].update(credibility="A")
c.save({"source": "announcement", "source_id": "c2x", "channel": "公司公告", "ts": now, "text": "官方：大单落地确认"})
s.judge.run(); s.pusher.dispatch(TRADING)
add("c3", "又一家媒体确认大单", now, event_title="大单落地传闻")
REPLY["又一家媒体确认大单"].update(credibility="A")
s.judge.run(); s.pusher.dispatch(TRADING)
check(db.one("SELECT COUNT(*) n FROM pushes WHERE kind='update'")["n"] == 1, "传闻被证实只推 1 次【更新】，之后不再重复")
print(f"\n通过 {sum(P)}/{len(P)}")
