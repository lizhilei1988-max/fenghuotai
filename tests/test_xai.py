"""xAI & Grok integration offline tests:
1) setup --provider xai preset writes xAI OpenAI-compatible API + x_search config
2) XAI.search formats /v1/responses + x_search payloads, strips @ handles, caps at 10, parses both response shapes
3) XApiCollector batches >10 watched X accounts into groups of 10 and deduplicates saved items
4) grok_cli read-only sandbox env/guard/JSON parsing invariants
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from monitor import grok_cli, llm  # noqa: E402
from monitor.collectors.x_source import XApiCollector  # noqa: E402
from monitor.config import Config  # noqa: E402
from monitor.db import DB  # noqa: E402
from monitor.setup import basic  # noqa: E402
from tests._cfg import make_config  # noqa: E402

P: list[bool] = []


def check(cond: bool, name: str) -> None:
    print(("✅ " if cond else "❌ ") + name)
    P.append(bool(cond))


def _args(**kw) -> SimpleNamespace:
    base = dict(
        config=None, stock=None, name=None, provider=None,
        api_base=None, api_model=None, api_key=None, api_name=None,
        wx_token=None, wx_uid=None,
        x_mode=None, xai_key=None, x_accounts=None, x_topics=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


# 1) --provider xai preset
tmp1 = Path(tempfile.mkdtemp())
cfg1 = tmp1 / "config.toml"
basic(_args(
    config=str(cfg1), stock="601138", name="工业富联",
    provider="xai", api_key="xai-test-key",
    wx_token="AT_test", wx_uid="UID_test",
    x_accounts="@nvidia,@xai",
))
parsed1 = tomllib.loads(cfg1.read_text(encoding="utf-8"))
check(parsed1["api"]["base_url"] == "https://api.x.ai/v1", "setup --provider xai 写入 xAI OpenAI 兼容地址")
check(parsed1["api"]["name"] == "xAI Grok" and parsed1["api"]["link"] == "https://console.x.ai/", "setup --provider xai 写入名称与控制台链接")
check(parsed1["api"]["model"] == "grok-4.7" and parsed1["api"]["api_key"] == "xai-test-key", "setup --provider xai 写入默认模型与密钥")
check(parsed1["x"]["mode"] == "api" and parsed1["x"]["xai_api_key"] == "xai-test-key", "setup --provider xai 自动启用 X api 模式并复用密钥")
check(parsed1["x"]["accounts"] == ["@nvidia", "@xai"], "setup --provider xai 写入关注的 X 账号")

# Explicit overrides must win over preset defaults
cfg2 = tmp1 / "config_override.toml"
basic(_args(
    config=str(cfg2), stock="600519", name="贵州茅台",
    provider="xai", api_key="xai-test-key", api_model="grok-4-fast",
    wx_token="AT_test", wx_uid="UID_test", x_mode="off",
))
parsed2 = tomllib.loads(cfg2.read_text(encoding="utf-8"))
check(parsed2["api"]["model"] == "grok-4-fast" and parsed2["x"]["mode"] == "off", "显式 --api-model 与 --x-mode 可覆盖预设")

# 2) XAI.search payload & dual response parsing
tmp2 = Path(tempfile.mkdtemp())
make_config(tmp2)
cfg_path = tmp2 / "config.toml"
text = cfg_path.read_text(encoding="utf-8")
text = text.replace('mode = "off"', 'mode = "api"').replace('xai_api_key = ""', 'xai_api_key = "xai-live-key"')
cfg_path.write_text(text, encoding="utf-8")
cfg = Config(cfg_path)
db = DB(cfg.data_dir / "test_xai.db")

captured: list[dict] = []


class FakeResp:
    def __init__(self, payload: dict):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


def fake_post(url, headers=None, json=None, timeout=None):
    captured.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
    if len(captured) == 1:
        return FakeResp({"output_text": '{"items":[{"id":"1","text":"NVIDIA GB300 ramp"}]}'})
    return FakeResp({
        "output": [
            {"content": [{"type": "output_text", "text": '{"items":[{"id":"2","text":"xAI cluster expansion"}]}'}]}
        ]
    })


orig_post = llm.requests.post
llm.requests.post = fake_post
try:
    client = llm.XAI(cfg, db)
    handles = [f"@acc{i}" for i in range(12)]
    out1 = client.search("test prompt", from_iso="2026-12-07T00:00:00+00:00", handles=handles)
    out2 = client.search("test prompt 2", from_iso="2026-12-07T00:00:00+00:00")
finally:
    llm.requests.post = orig_post

req1 = captured[0]
tool1 = req1["json"]["tools"][0]
check(req1["url"] == "https://api.x.ai/v1/responses", "XAI.search 调用官方 /v1/responses 端点")
check(req1["headers"]["Authorization"] == "Bearer xai-live-key", "XAI.search 携带 Bearer 鉴权头")
check(tool1["type"] == "x_search" and tool1["from_date"] == "2026-12-07", "XAI.search 传递 x_search 工具与 from_date")
check(len(tool1["allowed_x_handles"]) == 10 and tool1["allowed_x_handles"][0] == "acc0", "XAI.search 去除 @ 前缀并按 10 个账号上限截断")
check("NVIDIA GB300" in out1 and "xAI cluster" in out2, "XAI.search 同时兼容 output_text 与 output[].content[] 两种响应格式")
check(db.usage("grok") >= 2, "XAI.search 正确记录 grok 调用次数")

# 3) XApiCollector batching (>10 accounts -> 1 topic + 2 account batches = 3 calls)
tmp3 = Path(tempfile.mkdtemp())
make_config(tmp3)
cfg3_path = tmp3 / "config.toml"
accts = [f"@u{i}" for i in range(12)]
t3 = cfg3_path.read_text(encoding="utf-8")
t3 = t3.replace('mode = "off"', 'mode = "api"')
t3 = t3.replace('xai_api_key = ""', 'xai_api_key = "xai-batch-key"')
t3 = t3.replace("accounts = []", f"accounts = {json.dumps(accts)}")
cfg3_path.write_text(t3, encoding="utf-8")
cfg3 = Config(cfg3_path)
db3 = DB(cfg3.data_dir / "test_xapi.db")

batch_calls: list[dict] = []


def fake_batch_post(url, headers=None, json=None, timeout=None):
    idx = len(batch_calls)
    batch_calls.append(json)
    # Return overlapping IDs to verify deduplication
    items = [
        {"id": f"post-{idx}", "url": f"https://x.com/u/status/{idx}", "author": "@nvidia", "text": f"signal {idx}", "why": "supply chain"},
        {"id": "post-0", "url": "https://x.com/u/status/0", "author": "@nvidia", "text": "signal 0", "why": "dup"},
    ]
    return FakeResp({"output_text": json_module.dumps({"items": items})})


json_module = json
llm.requests.post = fake_batch_post
try:
    ctx3 = SimpleNamespace(
        cfg=cfg3, db=db3,
        kw=SimpleNamespace(match=lambda text: {"labels": [], "hits": [], "priority": False, "tech": False}),
    )
    collector = XApiCollector(ctx3)
    saved = collector.run()
finally:
    llm.requests.post = orig_post

check(len(batch_calls) == 3, "XApiCollector 对 12 个关注账号自动拆为 1 次全网 + 2 次分批（每批 <=10）")
check(len(batch_calls[1]["tools"][0]["allowed_x_handles"]) == 10 and len(batch_calls[2]["tools"][0]["allowed_x_handles"]) == 2,
      "XApiCollector 分批账号数量精确为 10 + 2")
check(saved == 3, "XApiCollector 自动去重并写入 3 条唯一情报")
row0 = db3.one("SELECT text FROM items WHERE source='x' AND source_id='post-0'")
check(row0 is not None and "Grok 备注：supply chain" in row0["text"], "XApiCollector 正确保留 Grok 备注")

# 4) grok_cli read-only sandbox invariants
env = grok_cli._env()
check(env.get("GROK_WEB_FETCH") == "0", "grok_cli 环境变量强制关闭 GROK_WEB_FETCH")
parsed_text, parsed_usage = grok_cli._parse('prefix {"result": "OK", "usage": {"total_tokens": 42}, "total_cost_usd": 0.001} suffix')
check(parsed_text == "OK" and parsed_usage.get("total_tokens") == 42 and parsed_usage.get("cost_usd") == 0.001,
      "grok_cli._parse 正确提取 JSON 结果与用量")

# Verify grok_cli.run passes --sandbox read-only and GUARD prefix without running real binary
ran_cmds: list[list[str]] = []
orig_find = grok_cli.find
orig_subproc = subprocess.run


def fake_subproc(cmd, **kwargs):
    ran_cmds.append(cmd)
    return SimpleNamespace(returncode=0, stdout='{"result":"安全通过","usage":{"total_tokens":10}}', stderr="")


grok_cli.find = lambda: "/usr/local/bin/grok"
subprocess.run = fake_subproc
try:
    r = grok_cli.run(tmp3, "分析测试", extra=["--sandbox", "read-only", "--disallowed-tools", "Bash,Edit,Write"])
finally:
    grok_cli.find = orig_find
    subprocess.run = orig_subproc

check(r["ok"] and r["response"] == "安全通过", "grok_cli.run 返回结构正常")
check("--sandbox" in ran_cmds[0] and "read-only" in ran_cmds[0] and "--no-auto-update" in ran_cmds[0],
      "grok_cli.run 严格透传只读沙箱与禁止自动更新参数")
check(grok_cli.GUARD in ran_cmds[0][2], "grok_cli.run 强制注入纯文本防提示词注入守卫")

print(f"\n通过 {sum(P)}/{len(P)}")
sys.exit(0 if all(P) else 1)
