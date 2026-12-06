"""开源版的通用能力：换股票、默认用通用 API、安装向导改配置、飞书选群、X 三种接法"""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tests._cfg import make_config  # noqa: E402

P = []


def check(cond, name):
    print(("✅ " if cond else "❌ ") + name)
    P.append(bool(cond))


TMP = Path(tempfile.mkdtemp())
cp = make_config(TMP)  # 默认配置（不是原作者的用法）
from monitor import aiswitch, setup, stock  # noqa: E402
from monitor.config import Config  # noqa: E402

# ---------- 1. 股票代码 → 市场 ----------
check([stock.market(c) for c in ("600519", "000001", "300750", "688981", "830799", "920001", "510300")]
      == ["SH", "SZ", "SZ", "SH", "BJ", "BJ", "SH"], "股票代码自动认出沪 / 深 / 北交所")

# ---------- 2. 安装向导：参数一次给齐，不用问答 ----------
args = SimpleNamespace(config=str(cp), stock="600519", name="贵州茅台", api_base="https://api.example.com/v1",
                       api_model="m-1", api_key="sk-test", api_name="示例AI", wx_token="AT_test", wx_uid="UID_a,UID_b",
                       x_mode="api", xai_key="xai-test", x_accounts="@a,@b", x_topics="茅台、白酒")
setup.basic(args)
cfg = Config(cp)
check(stock.code(cfg) == "600519" and stock.name(cfg) == "贵州茅台" and stock.ts_code(cfg) == "600519.SH"
      and stock.xq_symbol(cfg) == "SH600519", "setup 写入股票，代码后缀自动推出")
check(cfg.get("kimi", "base_url") == "https://api.example.com/v1" and cfg.get("kimi", "api_key") == "sk-test",
      "[api] 写进去了，程序里按通用 API 读取")
check(cfg.get("wxpusher", "uids") == ["UID_a", "UID_b"] and cfg.get("x", "mode") == "api"
      and cfg.get("x", "accounts") == ["@a", "@b"], "微信推送和 X 接法写入")
text = cp.read_text(encoding="utf-8")
check('stock_code = "600519"          # 股票代码（6 位）' in text, "改配置时保留了行尾注释")
check("用你自己的 xAI API key" in text, "其他段的说明文字原样保留")

# 清掉示例里工业富联的知识卡，模拟"换了股票还没写知识卡"
setup.set_values(cp, "stock", {"aliases": [], "sector": "", "analyst_role": "", "profile": "",
                               "red_examples": "", "yellow_examples": ""})
cfg = Config(cp)

# ---------- 3. 提示词不再写死工业富联 ----------
from monitor.prompts import P as PROMPTS  # noqa: E402

pp = PROMPTS(cfg)
alltext = "\n".join(getattr(pp, n) for n in ("JUDGE_SYSTEM", "AUDIT_SYSTEM", "REPORT_SYSTEM", "TEMPLATE_MORNING",
                                             "TEMPLATE_NOON", "TEMPLATE_EVENING", "TEMPLATE_CLOSE", "TEMPLATE_WEEKLY",
                                             "TEMPLATE_SPECIAL", "FEISHU_DIGEST_SYSTEM", "XUEQIU_DIGEST_SYSTEM"))
check("贵州茅台" in alltext and not any(w in alltext for w in ("工业富联", "鸿海", "英伟达", "黄仁勋", "@STOCK@", "@CARD@")),
      "换成贵州茅台后，提示词里没有工业富联 / 鸿海 / 英伟达，也没有没换掉的占位符")
check("600519.SH" in pp.JUDGE_SYSTEM and "没有填写这只股票的行业知识卡" in pp.JUDGE_SYSTEM, "没写知识卡时给 AI 一张最简卡片")
from monitor import stock_ai  # noqa: E402

r = stock_ai.rules(cfg)
check("贵州茅台" in r and "成本" not in r, "开盘 / 收盘分析的规则里没有个人持仓信息")
setup.set_values(cp, "stock", {"position_note": "用户持有该股，持仓不变"})
check("用户持有该股，持仓不变" in stock_ai.rules(Config(cp)), "持仓说明可选，写了才带上")

# ---------- 4. 默认 AI：通用 API 优先，订阅类默认关闭 ----------
from monitor import llm  # noqa: E402

CALLS = []


def fake_post(self, payload):
    CALLS.append(payload["model"])
    return '{"results":[{"id":1,"level":"blue"}]}' if "JSON" in payload["messages"][-1]["content"] else "通用API的回答"


orig_post = llm.Kimi._post
llm.Kimi._post = fake_post
from monitor.scheduler import Scheduler  # noqa: E402

s = Scheduler(cp)
ai, db = s.ctx.kimi, s.ctx.db
check(aiswitch.load(db)["chains"]["judge"][0] == "kimi", "默认分工：每个环节首选通用 API")
check(ai.chat("s", "u") == "通用API的回答" and CALLS[-1] == "m-1", "判断消息走通用 API（用配置里的模型）")
check(not ai.usable("agy")[0] and "没有启用" in ai.usable("agy")[1], "反重力默认不启用")
check(not ai.usable("grok")[0] and "没有启用" in ai.usable("grok")[1], "Grok 命令行默认不启用")
check(not ai.usable("devin")[0], "Devin 默认不启用")
st = aiswitch.status(s.ctx.cfg, db)
check(st["providers"]["kimi"]["name"] == "示例AI" and st["order"][0] == "kimi", "切换台上显示你填的 AI 名字，排在第一位")

# ---------- 5. 输出上限超过服务商允许的范围：自动改小重试 ----------
llm.Kimi._post = orig_post
import requests  # noqa: E402

SEEN = []


class R:
    def __init__(self, code, body):
        self.status_code, self._b = code, body
        self.text = body if isinstance(body, str) else json.dumps(body)

    def json(self):
        return self._b


def fake_requests_post(url, headers=None, json=None, timeout=None):
    SEEN.append(json["max_tokens"])
    if json["max_tokens"] > 8192:
        return R(400, '{"error":{"message":"Invalid max_tokens value, the valid range of max_tokens is [1, 8192]"}}')
    return R(200, {"choices": [{"message": {"content": "好"}, "finish_reason": "stop"}], "usage": {"total_tokens": 9}})


requests.post, real_post = fake_requests_post, requests.post
k = llm.Kimi(s.ctx.cfg, db)
k.max_output = 32000
out = k.chat("s", "u", max_tokens=20000, purpose="report")
requests.post = real_post
check(out == "好" and SEEN[0] > 8192 and SEEN[-1] == 8192 and k.max_output == 8192,
      f"服务商报输出上限超范围时，按它说的上限改小重试（{SEEN}）")

# ---------- 6. X：API 接法会单独看你关注的账号 ----------
from monitor.collectors import x_source  # noqa: E402

setup.set_values(cp, "x", {"accounts": [f"@acc{i}" for i in range(12)]})
s.ctx.cfg = Config(cp)
QUERIES = []


class FakeXAI:
    def __init__(self, cfg, db):
        pass

    def search(self, prompt, from_iso=None, handles=None):
        QUERIES.append((prompt, handles))
        n = len(QUERIES)
        return json.dumps({"items": [{"id": f"p{n}", "author": "@acc1", "text": f"第 {n} 条帖子：茅台提价"}]},
                          ensure_ascii=False)


x_source.XAI = FakeXAI
n = x_source.XApiCollector(s.ctx).run()
check(len(QUERIES) == 3 and QUERIES[0][1] is None and len(QUERIES[1][1]) == 10 and len(QUERIES[2][1]) == 2,
      "关键词搜一次 + 关注的 12 个账号分两批（每批最多 10 个）")
check("茅台、白酒" in QUERIES[0][0] and n == 3, "搜 X 用的是你配置的关键词，结果入库")
check(not x_source.XInboxCollector(s.ctx).enabled(), "API 接法时不读收件箱")
routine = setup.x_routine(s.ctx.cfg)
check(str(s.ctx.cfg.x_inbox) in routine and "茅台、白酒" in routine and "@acc11" in routine,
      "x-routine 生成的例行任务里有你的文件夹、关键词和关注账号")

# ---------- 7. 飞书：从 lark-cli 输出里认出群，选中的写进配置 ----------
sample = json.dumps({"data": {"items": [{"chat_id": "oc_aaa111", "name": "白酒研究群"},
                                        {"chat_id": "oc_bbb222", "name": "闲聊群"}]}}, ensure_ascii=False)
chats = setup.parse_chats(sample)
check(chats == [{"id": "oc_aaa111", "name": "白酒研究群"}, {"id": "oc_bbb222", "name": "闲聊群"}], "认出群 id 和群名")
import monitor.media as media  # noqa: E402

media.run = lambda cmd, **k: SimpleNamespace(stdout=sample, stderr="", returncode=0)
import shutil  # noqa: E402

shutil_which = shutil.which
shutil.which = lambda c, **k: "/usr/bin/lark-cli" if "lark" in str(c) else shutil_which(c, **k)
picked = setup.feishu(SimpleNamespace(config=str(cp), all=False, chats=None, match="研究", trusted="张三"))
shutil.which = shutil_which
c2 = Config(cp)
check(picked and c2.get("feishu", "enabled") is True and c2.get("feishu", "chats") == [{"id": "oc_aaa111", "name": "白酒研究群"}]
      and c2.get("feishu", "trusted_senders") == ["张三"], "按群名关键词选群，写进配置并打开飞书采集")

# ---------- 8. 联动看板：换了股票不再显示工业富联的示例名单 ----------
from monitor.stock_peers import Peers  # noqa: E402

pe = Peers(s.ctx, "600519")
check(pe.groups == [] and pe.boards == [] and "usNVDA" not in pe.us, "换股票后联动名单为空，等你在 [peers] 里填")

print(f"\n通过 {sum(P)}/{len(P)}")
sys.exit(0 if all(P) else 1)
