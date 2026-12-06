"""离线测试：不连任何外部服务，用模拟的 Kimi 跑通 采集→判断→归并→推送→异动→报告 全流程
运行：python3 tests/test_offline.py
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="fii_test_"))
from tests._cfg import make_config, use_legacy_chains  # noqa: E402
_cp = make_config(TMP, api_key="test-key", legacy=True)
_cp.write_text(_cp.read_text(encoding="utf-8").replace("chats = [\n", 'chats = [\n  { id = "oc_test", name = "测试群A" },\n', 1),
               encoding="utf-8")

from monitor.collectors.feishu import extract_text  # noqa: E402
from monitor.scheduler import Scheduler  # noqa: E402
from monitor.timeutil import TRADING, ts  # noqa: E402

PASS = []


def check(cond, name):
    print(("✅ " if cond else "❌ ") + name)
    PASS.append(bool(cond))


# ---------- 模拟 Kimi ----------
def fake_post(self, payload):
    sys_prompt = payload["messages"][0]["content"]
    user = payload["messages"][-1]["content"]
    if isinstance(user, list):
        return "图中为工业富联分时走势，午后放量拉升。"
    if "逐条判断" in user:
        data = json.loads(user.split("\n", 1)[1].split("\n\n只输出 JSON")[0])
        res = []
        for m in data["待判断消息"]:
            t = m["内容"]
            if "公告" in t:
                r = dict(level="red", credibility="A", impact="利好", summary="公司公告：签订重大合同",
                         reason="订单直接增厚业绩", event_title="重大合同公告")
            elif "GB300" in t:
                ref = next((e["编号"] for e in data["近期已知事件"] if "GB300" in e["标题"]), None)
                r = dict(level="blue", credibility="D", impact="利好", summary="传 GB300 出货提速",
                         reason="出货提速利好服务器营收", event_ref=ref, event_title="GB300出货提速传闻")
            elif "半导体" in t:
                r = dict(level="blue", credibility="B", impact="中性", summary="半导体板块走强", reason="板块情绪", tech=True,
                         event_title="半导体板块走强")
            else:
                r = dict(level="grey", credibility="D", impact="中性", summary="闲聊", reason="")
            r["id"] = m["id"]
            res.append(r)
        return json.dumps({"results": res}, ensure_ascii=False)
    if "复核员" in sys_prompt:
        return '{"missed": []}'
    if "模板" in user:
        return "【报告】一句话：测试结论\n\n一、……"
    if "整理" in sys_prompt:
        return "- 主题一：测试要点"
    if "异动描述" in sys_prompt or "最可能的原因" in sys_prompt:
        return "疑因重大合同公告"
    return "OK"


from monitor import llm  # noqa: E402

llm.Kimi._post = fake_post

s = Scheduler(TMP / "config.toml")
use_legacy_chains(s.ctx.db)
db = s.ctx.db

# ---------- 1. 飞书消息解析 ----------
check(extract_text({"content": '{"text":"工业富联 今天放量"}'}) == "工业富联 今天放量", "飞书 text 消息解析")
post = {"content": json.dumps({"title": "研报", "content": [[{"tag": "text", "text": "英伟达 GB300 出货"}]]})}
check("GB300" in extract_text(post) and "研报" in extract_text(post), "飞书 post 富文本解析")

# ---------- 2. 关键词 ----------
m = s.ctx.kw.match("黄仁勋称 GB300 需求强劲")
check(m["priority"] and "英伟达" in m["labels"], "关键词：黄仁勋 → 英伟达圈，优先")
m = s.ctx.kw.match("富士康 iPhone 工厂招工")
check(not m["priority"], "关键词：富士康招工新闻降权")
m = s.ctx.kw.match("OpenAI 发布新模型")
check(m["priority"] and "大模型发布" in m["labels"], "关键词：大模型发布")
m = s.ctx.kw.match("今天半导体板块大涨")
check(m["tech"], "关键词：科技板块标记")

# ---------- 3. 采集入库（模拟） ----------
now = ts()
items = [
    {"source": "announcement", "source_id": "a1", "channel": "公司公告", "ts": now - 60, "text": "【公告】关于签订重大合同的公告"},
    {"source": "feishu", "source_id": "m1", "channel": "测试群A", "author": "张三", "ts": now - 50, "text": "听说 GB300 出货提速"},
    {"source": "xueqiu", "source_id": "x1", "channel": "雪球", "author": "李四", "ts": now - 40, "text": "GB300 出货提速了？",
     "meta": {"reply": 10, "like": 20}},
    {"source": "feishu", "source_id": "m2", "channel": "测试群A", "author": "王五", "ts": now - 30, "text": "哈哈哈"},
    {"source": "feishu", "source_id": "m3", "channel": "测试群A", "author": "王五", "ts": now - 20, "text": "半导体板块全线走强"},
]
from monitor.collectors.base import Collector  # noqa: E402

c = Collector(s.ctx)
ids = [c.save(dict(i)) for i in items]
check(all(ids), "5 条消息入库")
check(c.save(dict(items[0])) is None, "重复消息自动去重")

# ---------- 4. X 收件夹 ----------
inbox = s.ctx.cfg.x_inbox
(inbox / "x_test.json").write_text(json.dumps({"kind": "x", "items": [
    {"id": "123", "url": "https://x.com/a/123", "author": "@leak", "time": now - 45,
     "text": "Rumor: GB300 shipments accelerating", "why": "出货节奏"}]}), encoding="utf-8")
import os  # noqa: E402

os.utime(inbox / "x_test.json", (time.time() - 60, time.time() - 60))
(inbox / "bad.json").write_text("这不是JSON", encoding="utf-8")
os.utime(inbox / "bad.json", (time.time() - 60, time.time() - 60))
n = s.collectors["x_inbox"].run()
check(n == 1, "X 收件夹：读入 Grok Bot 写的文件")
check((inbox / "processed" / "x_test.json").exists() and (inbox / "failed" / "bad.json").exists(),
      "X 收件夹：成功文件归档、格式错误文件进 failed")

# ---------- 5. AI 判断 + 事件归并 + 多源升级 ----------
done = s.judge.run()
check(done == 6, f"AI 判断 6 条（实际 {done}）")
red = db.one("SELECT * FROM items WHERE source='announcement'")
check(red["level"] == "red" and red["credibility"] == "A", "公告判为红色、可信度 A")
ev = db.q("SELECT * FROM events WHERE title LIKE '%GB300%'")
check(len(ev) == 1 and ev[0]["source_count"] == 3, f"GB300 传闻：3 个来源归并为 1 个事件（{[dict(e)['source_count'] for e in ev]}）")
check(ev and ev[0]["level"] == "yellow", "多源传播：蓝色传闻自动升级为黄色")
grey = db.one("SELECT level FROM items WHERE source_id='m2'")
check(grey["level"] == "grey", "闲聊判为噪音")

# ---------- 6. 推送规则 ----------
s.pusher.dispatch(TRADING)
kinds = [r["kind"] for r in db.q("SELECT kind FROM pushes")]
check("red" in kinds, "红色立刻单条推送")
check("yellow" in kinds, "盘中黄色立刻单条推送")
check(any(k.startswith("batch_blue") for k in kinds), "盘中蓝色打包推送")
before = len(kinds)
s.pusher.dispatch(TRADING)
check(len(db.q("SELECT kind FROM pushes")) == before, "已推送的事件不重复推")

# 后续官方确认 → 【更新】
c.save({"source": "announcement", "source_id": "a2", "channel": "公司公告", "ts": now, "text": "【公告】GB300 相关重大合同公告"})
db.x("UPDATE events SET credibility='D' WHERE title LIKE '%GB300%'")

# ---------- 7. 行情异动 ----------
from monitor.anomaly import AnomalyDetector  # noqa: E402

det = AnomalyDetector(s.ctx)
s.ctx.cal.in_continuous_auction = lambda dt=None: True
t0 = ts()
db.x("INSERT INTO quotes VALUES(?,?,?,?,?,?)", (t0 - 300, "601138", 50.0, 50.0, 1000, 1))
db.x("INSERT INTO quotes VALUES(?,?,?,?,?,?)", (t0, "601138", 51.6, 50.0, 2000, 1))
db.x("INSERT INTO quotes VALUES(?,?,?,?,?,?)", (t0, "510300", 4.0, 4.0, 1, 1))
hits = det.check()
kinds = {h["kind"] for h in hits}
check("fast" in kinds, "异动：5 分钟急涨 3.2% 被识别")
check("level+3" in kinds, "异动：日内首次突破 +3% 被识别")
check("diverge" in kinds, "异动：与沪深300 偏离 被识别")
check(not det.check() or all(h["kind"] not in ("fast", "level+3") for h in det.check()), "异动：冷却期内不重复提醒")
s.handle_anomaly(hits)
check(db.one("SELECT COUNT(*) n FROM pushes WHERE kind='anomaly'")["n"] == 1, "异动推送并记录")

# ---------- 8. 报告 ----------
s.reporter.morning()
s.reporter.noon()
s.reporter.evening()
s.reporter.feishu_digest("晚")
s.reporter.xueqiu_digest("晚")
rep = list((TMP / "reports").glob("*.md"))
check(len(rep) == 5, f"早报/午报/晚报/飞书整理/雪球整理 都已生成（{len(rep)} 份）")

# ---------- 9. 额度管家 ----------
k = s.ctx.kimi
k.per_5h, k.reserve = 10, 5
used = k.used_5h()
check(k.remaining("judge") == max(0, 5 - used) and k.remaining("report") == max(0, 10 - used), "额度管家：报告有预留额度")
from monitor.llm import BudgetExceeded  # noqa: E402

c.save({"source": "feishu", "source_id": "m9", "channel": "测试群A", "ts": now, "text": "工业富联 新消息"})
try:
    k.chat("s", "u")
    raised = False
except BudgetExceeded:
    raised = True
check(raised, "额度管家：超过 5 小时上限后停止调用")
s.judge.run()
check(db.one("SELECT stage FROM items WHERE source_id='m9'")["stage"] == "new", "额度不足时消息暂存，等待补判断")
db.set_state("kimi_budget_blocked_since", ts() - 1200)
s.fallback_push()
check(db.one("SELECT COUNT(*) n FROM pushes WHERE kind='fallback'")["n"] == 1, "额度受阻：关键词命中的消息先推送")

# ---------- 10. 时段 ----------
from datetime import datetime  # noqa: E402
from monitor.timeutil import BJ, Calendar  # noqa: E402

cal = Calendar(["2026-10-01"])
check(cal.session(datetime(2026, 11, 23, 10, 0, tzinfo=BJ)) == "trading", "时段：周一 10:00 为盘中")
check(cal.session(datetime(2026, 11, 22, 10, 0, tzinfo=BJ)) == "after", "时段：周日为盘后")
check(cal.session(datetime(2026, 10, 1, 10, 0, tzinfo=BJ)) == "after", "时段：法定假日为盘后")
check(cal.session(datetime(2026, 11, 23, 3, 0, tzinfo=BJ)) == "night", "时段：凌晨为深夜")

# ---------- 11. 2026-11-24 修复：飞书时间、旧公告、雪球、系统状态 ----------
import os  # noqa: E402
import types  # noqa: E402
from datetime import timedelta  # noqa: E402

from monitor.collectors import feishu as feishu_mod  # noqa: E402
from monitor.collectors.announcements import AnnouncementCollector  # noqa: E402
from monitor.collectors.xueqiu import XueqiuCollector, check as xq_check  # noqa: E402
from monitor.collectors.xueqiu_browser import WafBlocked, json_from_page  # noqa: E402
from monitor.timeutil import local_shift_to_real, parse_time  # noqa: E402

_old_tz = os.environ.get("TZ")
os.environ["TZ"] = "America/Los_Angeles"  # 模拟海外时区的 Mac（以美国西部时间为例）
time.tzset()

bj = lambda *a: int(datetime(*a, tzinfo=BJ).timestamp())  # noqa: E731
check(parse_time("2026-10-30 21:42:19:713") == bj(2026, 10, 30, 21, 42, 19), "时间：东方财富带毫秒的公告时间能解析")
check(parse_time("2026-11-23 19:31:00", naive_tz=None) == bj(2026, 11, 24, 11, 31),
      "时间：本机（美国西部）时间 11-23 19:31 = 北京 11-24 11:31")
check(parse_time("2026-11-24 11:31:00") == bj(2026, 11, 24, 11, 31), "时间：不带时区默认仍按北京时间")
check(local_shift_to_real(bj(2026, 11, 23, 19, 31)) == 16 * 3600, "时间：美国西部冬令时误差 16 小时")
check(local_shift_to_real(bj(2026, 7, 1, 10, 0)) == 15 * 3600, "时间：美国西部夏令时误差 15 小时")
future = (datetime.now(BJ) + timedelta(hours=10)).strftime("%Y-%m-%d %H:%M:%S")
check(abs(feishu_mod.msg_time(future) - ts()) < 5, "飞书：解析出未来时间时兜底为当前时间")

# 飞书：已入库的消息不再重复识别图片、调用 AI 看图
calls = []
fake_msgs = {"messages": [
    {"message_id": "fm1", "create_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
     "content": '{"text":"工业富联 图"}', "resources": [{"local_path": "a.png"}]},
]}
feishu_mod.run = lambda cmd, cwd=None, timeout=120: types.SimpleNamespace(
    returncode=0, stdout=json.dumps(fake_msgs), stderr="")
fc = feishu_mod.FeishuCollector(s.ctx)
fc._process_attachment = lambda path, r: calls.append(path) or {"type": "image", "label": "图片文字", "text": "x"}
fc._run_chat({"id": "oc_fix", "name": "修复测试群"})
fc._run_chat({"id": "oc_fix", "name": "修复测试群"})
row = db.one("SELECT ts FROM items WHERE source='feishu' AND source_id='fm1'")
check(len(calls) == 1, f"飞书：同一条消息只处理一次附件（实际 {len(calls)} 次）")
check(row and abs(row["ts"] - ts()) < 120, "飞书：新消息时间按本机时区解析，等于真实时间")

# 公告：上一个交易日之前发布的、发布时间不明的，只存档不判断
ac = AnnouncementCollector(s.ctx)
ac._save("ann_new", "今日公告", ts(), "")
ac._save("ann_old", "十月旧公告", ts() - 30 * 86400, "")
ac._save("ann_none", "时间不明公告", "坏时间", "")
st = {r["source_id"]: r["stage"] for r in db.q("SELECT source_id, stage FROM items WHERE source='announcement'")}
check(st.get("ann_new") == "new" and st.get("ann_old") == "skipped" and st.get("ann_none") == "skipped",
      f"公告：新公告待判断、旧公告和时间不明的只存档（{st.get('ann_new')}/{st.get('ann_old')}/{st.get('ann_none')}）")

# 一次性修正历史数据
for k in ("migr:feishu_tz_v1", "migr:announce_backfill_v1"):
    db.set_state(k, None)
now_ = ts()
shifted = now_ - 16 * 3600 - 300  # 以前存成了早 16 小时的时间
iid = db.add_item({"source": "feishu", "source_id": "old_fs", "channel": "测试群A", "ts": shifted, "text": "旧飞书"})
ev_fs = db.x("INSERT INTO events(title,level,first_ts,last_ts) VALUES('飞书事件','yellow',?,?)", (shifted, shifted))
db.x("UPDATE items SET event_id=?, stage='judged' WHERE id=?", (ev_fs, iid))
db.set_state("feishu_cursor:oc_old", shifted)
aid = db.add_item({"source": "announcement", "source_id": "old_ann", "channel": "公司公告", "ts": None, "text": "【公告】旧"})
ev_ann = db.x("INSERT INTO events(title,level,first_ts,last_ts) VALUES('旧公告事件','red',?,?)", (now_, now_))
db.x("UPDATE items SET event_id=?, stage='judged' WHERE id=?", (ev_ann, aid))
done = db.migrate()
fixed = db.one("SELECT ts FROM items WHERE id=?", (iid,))["ts"]
check(abs(fixed - (now_ - 300)) < 5, f"修正：历史飞书消息时间加回 16 小时（{done}）")
check(abs(db.one("SELECT last_ts FROM events WHERE id=?", (ev_fs,))["last_ts"] - (now_ - 300)) < 5,
      "修正：相关事件的时间同步更新")
check(abs(db.get_state("feishu_cursor:oc_old") - (now_ - 300)) < 5, "修正：飞书拉取游标同步更新")
check(db.one("SELECT level FROM events WHERE id=?", (ev_ann,))["level"] == "grey", "修正：旧公告误报的事件降为灰色")
check(db.migrate() == [], "修正：只执行一次")

if _old_tz is None:
    os.environ.pop("TZ", None)
else:
    os.environ["TZ"] = _old_tz
time.tzset()

# 雪球：浏览器页面解析、防火墙识别、读取方式依次降级
check(json_from_page('<html><body><pre>{"list": [{"id": 1}]}</pre></body></html>')["list"][0]["id"] == 1,
      "雪球：从浏览器页面取出 JSON")
try:
    json_from_page('<textarea id="renderData" style="display:none">{"_waf_bd8ce2ce37":"x"}</textarea>')
    waf = False
except WafBlocked:
    waf = True
check(waf, "雪球：识别防火墙验证页")
try:
    xq_check({"error_code": "400016", "error_description": "请重新登录"})
    err = ""
except RuntimeError as e:
    err = str(e)
check("400016" in err and "登录" in err, "雪球：要求登录时给出提示")
xq = XueqiuCollector(s.ctx)


def _waf(_):
    raise WafBlocked("普通请求被雪球防火墙拦截")


xq.fetchers = lambda force_all=False: [("requests", _waf),
                                       ("Chrome 无头模式", lambda pl: [{"list": [{"id": 7, "text": "富联不错",
                                                                               "created_at": ts() * 1000,
                                                                               "user": {"screen_name": "甲"}}]}] * len(pl))]
check(xq.run() == 1, "雪球：普通请求被拦后改用浏览器读取并入库")
check((db.get_state("xueqiu_waf_until") or 0) > ts(), "雪球：被拦后 6 小时内直接用浏览器")

# 系统状态：停用的来源不显示旧报错；AI 判断恢复后清掉连续失败
db.health_err("xueqiu", "旧报错")
s.ctx.cfg.raw.setdefault("xueqiu", {})["enabled"] = False
summ = s.health.summary()
check(summ.get("雪球") == "已停用", f"系统状态：雪球停用时显示「已停用」（{summ.get('雪球')}）")
s.ctx.cfg.raw["xueqiu"]["enabled"] = True
for _ in range(3):
    db.health_err("judge", "无法解析 JSON")
db.health_ok("judge", 5)
check(db.one("SELECT consecutive_errors FROM health WHERE source='judge'")["consecutive_errors"] == 0,
      "系统状态：AI 判断成功后清掉连续失败")

# 雪球测试命令改配置
import run as run_mod  # noqa: E402

cfg_copy = TMP / "config_copy.toml"
cfg_copy.write_text((TMP / "config.toml").read_text(encoding="utf-8").replace(
    "[xueqiu]\nenabled = true", "[xueqiu]\nenabled = false"), encoding="utf-8")
run_mod.set_xueqiu_config(cfg_copy, enabled=True, mode="browser")
import tomllib  # noqa: E402

xc = tomllib.loads(cfg_copy.read_text(encoding="utf-8"))["xueqiu"]
check(xc["enabled"] is True and xc["mode"] == "browser" and xc["symbol"] in ("", "SH601138"),
      "雪球：测试成功后自动打开采集并记下读取方式")

# ---------- 12. 2026-11-24 修复：Kimi 思考占用输出上限，判断结果被截断或为空 ----------
from monitor.llm import parse_json, salvage_list  # noqa: E402

kc = s.ctx.kimi
kc.per_5h, kc.reserve, kc.rate_limited_until = 10000, 0, 0
db.x("UPDATE items SET stage='judged' WHERE stage='new'")
db.set_state("judge_fail_streak", None)

trunc = ('{"results": [{"id": 1, "level": "blue", "summary": "甲"}, {"id": 2, "level": "grey", "summary": "乙"},'
         ' {"id": 3, "level": "red", "summ')
check([o["id"] for o in salvage_list(trunc, "results")] == [1, 2], "Kimi：截断的输出里能取出已写完整的 2 条")
check(salvage_list("", "results") == [] and salvage_list('{"results": [', "results") == [],
      "Kimi：空输出或只有开头时不硬凑结果")
try:
    parse_json(trunc)
    bad = False
except ValueError:
    bad = True
check(bad, "Kimi：截断的输出不会被当成完整结果")

calls = []


def make_post(script):
    """script：每次调用依次返回 (正文, 结束原因)，用完后重复最后一个"""
    def _p(self, payload):
        content, fr = script[min(len(calls), len(script) - 1)]
        calls.append(payload["max_tokens"])
        self._set_meta({"finish_reason": fr, "usage": {"completion_tokens": payload["max_tokens"]},
                        "max_tokens": payload["max_tokens"], "content_chars": len(content)})
        return content
    return _p


llm.Kimi._post = make_post([("OK", "stop")])
kc.chat("s", "u", max_tokens=300)
check(calls[-1] == 300 + kc.headroom == 6300, f"Kimi：每次调用自动多留思考余量（上限 {calls[-1]}）")
kc.chat("s", "u", max_tokens=10 ** 6)
check(calls[-1] == kc.max_output == 32000, "Kimi：输出上限不超过 max_output_tokens")

calls.clear()
llm.Kimi._post = make_post([("", "length"), (json.dumps({"results": [{"id": 1, "level": "grey"}]}), "stop")])
data = kc.chat_json("s", "u", max_tokens=1000)
check(data == {"results": [{"id": 1, "level": "grey"}]} and len(calls) == 2 and calls[1] == 2 * calls[0],
      f"Kimi：输出为空或被截断时，上限翻倍重试一次（{calls}）")


def judge_post(keep):
    """模拟判断：只写完前 keep 条，第 keep+1 条写到一半被截断"""
    def _p(self, payload):
        user = payload["messages"][-1]["content"]
        data = json.loads(user.split("\n", 1)[1].split("\n\n只输出 JSON")[0])
        ids = [m["id"] for m in data["待判断消息"]]
        calls.append(len(ids))
        res = [dict(id=i, level="blue", credibility="C", impact="中性", summary=f"测试消息{i}", reason="测试",
                    event_title=f"测试事件{i}") for i in ids[:keep]]
        text = json.dumps({"results": res}, ensure_ascii=False)
        cut = keep < len(ids)
        if cut:
            text = text[:-2] + ', {"id": %d, "level": "bl' % ids[keep]
        self._set_meta({"finish_reason": "length" if cut else "stop", "max_tokens": payload["max_tokens"]})
        return text
    return _p


jids = [c.save({"source": "feishu", "source_id": f"j{i}", "channel": "测试群A", "author": "赵六",
                "ts": now - 10 + i, "text": f"英伟达 测试消息 {i}"}) for i in range(4)]
calls.clear()
llm.Kimi._post = judge_post(2)
n = s.judge.run()
stages = [db.one("SELECT stage FROM items WHERE id=?", (i,))["stage"] for i in jids]
check(n == 2 and stages == ["judged", "judged", "new", "new"] and len(calls) == 2,
      f"判断：输出被截断时先用写完整的 2 条，其余保留下一轮（{n}，{stages}，调用 {len(calls)} 次）")
check(db.get_state(f"miss:{jids[2]}") is None and db.get_state("judge_fail_streak") == 1,
      "判断：被截断没写到的不算漏判，下一轮减半打包")
llm.Kimi._post = judge_post(99)
n = s.judge.run()
check(n == 2 and db.one("SELECT COUNT(*) n FROM items WHERE stage='new'")["n"] == 0
      and db.get_state("judge_fail_streak") is None, "判断：下一轮补判完成，恢复正常打包")

more = [c.save({"source": "feishu", "source_id": f"k{i}", "channel": "测试群A", "author": "赵六",
                "ts": now - 5, "text": f"英伟达 补充消息 {i}"}) for i in range(8)]
db.set_state("judge_fail_streak", 3)
calls.clear()
s.judge.run(max_batches=1)
check(calls and calls[0] == 5, f"判断：连续出错 3 次后每批只打包 40÷8=5 条（实际 {calls[:1]}）")
s.judge.run()
check(s.judge.batch_cap() == 56, f"判断：每批最多 56 条，保证思考余量加正文放得下（{s.judge.batch_cap()}）")

one = c.save({"source": "feishu", "source_id": "z1", "channel": "测试群A", "author": "赵六", "ts": now,
              "text": "英伟达 单条消息"})
db.set_state("judge_fail_streak", None)
llm.Kimi._post = make_post([("", "length")])
errs = []
for _ in range(3):
    try:
        s.judge.run()
    except ValueError as e:
        errs.append(str(e))
st = db.one("SELECT stage FROM items WHERE id=?", (one,))["stage"]
check(len(errs) == 3 and "保留" in errs[0] and "结束原因 length" in errs[0],
      "判断：输出始终为空时报错写明原因（被截断），消息先保留")
check(st == "skipped", "判断：同一条消息连续 3 次判断不出来才跳过，不会一直卡住")

llm.Kimi._post = fake_post
print(f"\n通过 {sum(PASS)}/{len(PASS)}")
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if all(PASS) else 1)
