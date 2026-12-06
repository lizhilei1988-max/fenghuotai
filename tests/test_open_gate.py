"""三图复盘 / 实时看盘台：只在页面打开时运行（离线测试）"""
import json, sys, tempfile, threading, time, urllib.request
from datetime import date, datetime, time as dtime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from monitor import fupan, web, scheduler  # noqa: E402

tmp = Path(tempfile.mkdtemp())
(tmp / "fupan").mkdir()
(tmp / "analysis").mkdir()
cfg = SimpleNamespace(data_dir=str(tmp), get=lambda *a: a[-1])

# 1) viewing / ping
assert not web.viewing("fupan") and not web.viewing("live")
srv = web.serve(cfg, 18848, None)
time.sleep(0.3)
r = json.loads(urllib.request.urlopen("http://127.0.0.1:18848/api/ping?page=fupan").read())
assert r["ok"] and r["busy"] is False and web.viewing("fupan") and not web.viewing("live")
urllib.request.urlopen("http://127.0.0.1:18848/live").read()
assert web.viewing("live")
web.SEEN.update(fupan=0.0, live=0.0)
assert not web.viewing("fupan")

# 2) fupan.refresh：补 AI 结论 + 收进收盘分析，latest 同步
d = date(2026, 12, 4)
res = {"summary": {"date": d.isoformat(), "lhb_ready": False}, "texts": []}
for name in (f"{d}.json", "latest.json"):
    (tmp / "fupan" / name).write_text(json.dumps(res), encoding="utf-8")
(tmp / "analysis" / f"{d}_收盘分析.md").write_text("收盘分析正文", encoding="utf-8")
assert fupan.missing_texts(cfg, d, res)
calls = []
fupan.narrative = lambda ctx, r: calls.append(1) or "AI结论"
ctx = SimpleNamespace(cfg=cfg)
fupan.refresh(ctx, d, True)
out = json.loads((tmp / "fupan" / "latest.json").read_text(encoding="utf-8"))
assert out["narrative"] == "AI结论" and len(calls) == 1
assert {t["kind"] for t in out["texts"]} == {"三图结论", "工业富联收盘分析"}
assert not fupan.missing_texts(cfg, d, out)

# 3) scheduler.fupan_on_open：关着不动；开着按需补，且同一天只补一次
state = {}
runs = []
fupan.run = lambda c, dd, lhb, narr: runs.append(("run", dd, lhb, narr))
fupan.refresh = lambda c, dd, ai: runs.append(("refresh", dd, ai))
class Cal:
    def is_trading_day(self, x): return x.weekday() < 5
    def prev_trading_day(self, x): return date(2026, 12, 3)
db = SimpleNamespace(get_state=state.get, set_state=lambda k, v: state.__setitem__(k, v))
s = scheduler.Scheduler.__new__(scheduler.Scheduler)
s.ctx = SimpleNamespace(cfg=cfg, cal=Cal(), db=db)
s.safe = lambda name, fn, *a, **k: fn(*a, **k)
s.bg = lambda name, fn: fn()
def at(hh, mm):
    scheduler.now_bj = lambda: datetime(2026, 12, 4, hh, mm)
# 关着：什么都不做
at(19, 0); s.fupan_on_open(); assert runs == []
# 开着、18:30 后、今天缺龙虎榜 → 整轮重跑一次
web.SEEN["fupan"] = time.time()
s.fupan_on_open(); assert runs == [("run", d, True, True)], runs
s.fupan_on_open(); assert len(runs) == 1  # 不重复
assert web.BUSY["fupan"] is False
# 16:00 打开、数据已有但没 AI 结论 → 只补 AI
runs.clear(); state.clear()
res2 = {"summary": {"date": d.isoformat(), "lhb_ready": False}, "texts": []}
(tmp / "fupan" / f"{d}.json").write_text(json.dumps(res2), encoding="utf-8")
at(16, 0); s.fupan_on_open(); assert runs == [("refresh", d, True)], runs
s.fupan_on_open(); assert len(runs) == 1
# 盘中打开 → 看上一交易日；那天文件不存在就不取数
runs.clear(); at(10, 0); s.fupan_on_open(); assert runs == []

# 4) 18:30 龙虎榜轮：关着跳过
runs.clear(); web.SEEN["fupan"] = 0.0
s._fupan_lhb(); assert runs == []
web.SEEN["fupan"] = time.time(); s._fupan_lhb(); assert runs == [("run", None, True, True)]
srv.shutdown() if hasattr(srv, "shutdown") else None
print("test_open_gate OK")
