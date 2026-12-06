# 烽火台 · A 股个股实时情报监控与推送

> Real-time A-share stock intel monitor & WeChat push alerts — Feishu groups, X, announcements, live market data, AI grading.

盯住一只 A 股，**24 小时**把散落在飞书付费群、X（推特）、公司公告、上证 e 互动、雪球和实时行情里的消息收拢到一起，交给 AI 逐条分级（🔴 重大 / 🟡 重要 / 🔵 参考 / ⚪ 噪音），重要的**第一时间推到你的微信**；每天自动出早报、午报、收盘报、晚报，收盘后生成「三图复盘」工作台，盘中有「实时看盘台」。

像烽火台一样：站在高处盯着动静，一有情况立刻点火传信。

**目前只支持 macOS**（开机自启用 launchd，图片识字用 macOS 自带的文字识别）。

> ⚠️ 本项目只做信息整理，**不构成任何投资建议**。AI 的判断可能出错，重要信息请以公告和原文为准。

---

## 让 AI 帮你部署（推荐）

把这个仓库的链接 https://github.com/lizhilei1988-max/fenghuotai 发给你的 AI 编程助手（Claude Code、Codex、Cursor 等能在你电脑上执行命令的助手），对它说：

> 读一下这个项目的 AGENTS.md，帮我在这台 Mac 上部署好。

它会按 [AGENTS.md](AGENTS.md) 一步步装好，过程中只会找你要这几样东西：

| 要准备的 | 用来做什么 | 哪里拿 |
|---|---|---|
| 想盯的股票 | 代码和名称，如 600519 贵州茅台 | — |
| 一个 AI 接口的 API key | 给消息分级、写报告 | DeepSeek、Kimi 开放平台、通义千问、智谱、OpenAI 等任选，兼容 OpenAI 格式就行 |
| WxPusher 的 appToken 和你的 UID | 推送到微信 | [wxpusher.zjiecode.com](https://wxpusher.zjiecode.com) 免费注册 |
| 你的飞书群（可选） | 读你加入的群里的消息 | 用你自己的飞书账号登录授权，然后勾选要监控的群 |
| 你的 X（可选） | 搜 X 上的相关帖子、看你关注的账号 | 自己的 xAI API key，或者让 Grok Bot 定时搜索交结果 |

## 自己动手部署

```bash
git clone https://github.com/lizhilei1988-max/fenghuotai.git ~/Documents/fenghuotai
cd ~/Documents/fenghuotai
bash deploy/install.sh                 # 建环境、装依赖、生成 config.toml、注册开机自启
.venv/bin/python run.py setup          # 问答式填写：股票、AI 接口、微信推送、X 接法
.venv/bin/python run.py draft-profile  # 让 AI 起草这只股票的行业知识卡和关键词（换股票时必做，之后检查一遍）
.venv/bin/python run.py setup-feishu   # 可选：选要监控的飞书群（先双击 scripts/飞书登录.command 登录）
.venv/bin/python run.py check          # 逐项检查
.venv/bin/python run.py test-push      # 微信应收到一条测试消息
.venv/bin/python run.py app            # 桌面上生成三个图标
```

需要 Python 3.11 以上（`brew install python@3.12`）。用飞书群还需要 Node.js（`brew install node`）。

## 它每天给你什么

| 内容 | 时间（北京时间） | 说明 |
|---|---|---|
| 🔴 红色实时推送 | 随时 | 重大信息、股价异动，立刻单条推，附 AI 深度分析 |
| 🟡 黄色推送 | 盘中立刻推，其他时间每小时打包 | 重要信息 |
| 🔵 蓝色小结 | 盘中每小时打包 | 参考信息、板块动态 |
| 早报 / 午报 / 收盘报 / 晚报 | 08:30 / 11:35 / 15:35 / 21:00 | 交易日 |
| 周末摘要 | 周日 20:00 | |
| 飞书群整理、雪球整理 | 08:30、21:00 | 按主题归纳，不是流水账 |
| 个股开盘初稿 / 收盘分析 | 09:33 / 收盘后约 15:45 | 收盘分析推到微信 |
| 大盘级重大事件专报 | 随时 | 国常会、国家队、降准降息这类，即使和个股无直接关系也会推 |
| 【系统】提醒 | 出问题时 | 来源断流、飞书登录过期、AI 额度用完 |

## 三个桌面工具

运行 `python3 run.py app` 后桌面上会有三个图标，双击打开独立窗口（网页只在本机 127.0.0.1 上，不对外）：

- **三图复盘工作台**：每个交易日收盘后，按"情绪、资金、风险"三张地图整理盘面——情绪温度、涨跌停与连板梯队、成交额前 20、板块资金、龙虎榜与游资、跌停与亏钱效应，再加重点票候选、明日观察清单和你自己的复盘笔记。页面里的数字全部由程序计算，AI 只写一段结论。复盘思路参考了抖音博主「马桶思想家」的三图复盘法。
- **实时看盘台**：盘中每分钟更新市场情绪、异动和提醒；个股专区每 15 秒刷新行情、大单、关联股联动、相关消息。看盘台本身不调用 AI。
- **AI 切换台**：每个环节（判断消息、写报告、深度分析、复盘结论、开盘 / 收盘分析、看图）用哪家 AI、按什么顺序兜底，点一下就切换，立刻生效。某家额度用完会自动交给下一家，恢复后自动切回。详见 [docs/AI切换台.md](docs/AI切换台.md)。

为了省额度，复盘工作台和看盘台只在你打开页面时才补数据。

## 信息来源

| 来源 | 怎么接 | 默认 |
|---|---|---|
| 飞书群 | 用你自己的飞书账号（官方命令行 lark-cli）读你加入的群，含图片和 PDF | 关，运行 `setup-feishu` 后打开 |
| X | 三选一：自己的 xAI API key / Grok Bot 等助手定时交结果 / 不接 | 不接 |
| 公司公告、e 互动 | 巨潮、东方财富、上证 e 互动公开页面 | 开 |
| 实时行情 | 腾讯行情、通达信（mootdx），每 10 秒，带异动检测 | 开 |
| 隔夜外盘 | 雅虎财经 | 开 |
| 雪球 | 个股讨论，需要登录 | 关 |
| 美国 SEC 公告 | 美国大客户 / 同业的 8-K、10-Q、10-K | 关 |
| tushare | 涨停原因、游资明细等增强数据，填你自己的 token | 关 |

详细步骤见 [docs/信息来源接入.md](docs/信息来源接入.md)。

## 换成你想盯的股票

1. `python3 run.py setup --stock 600519 --name 贵州茅台`
2. `python3 run.py draft-profile`：让 AI 起草行业知识卡（`config.toml` 的 `[stock]`）、搜 X 的关键词和关键词表（`keywords.toml`）。**AI 写的可能有过时或不准的地方，请打开检查一遍**——知识卡写得越具体，分级越准。
3. 按需改 `[quotes.benchmarks]` 对比基准、`[overseas]` 海外关联标的、`[peers]` 看盘台的联动名单、`[calendar] monthly` 每月固定事件。

仓库里的 `config.example.toml` 和 `keywords.toml` 以工业富联（601138）为完整示例，可以对照着写。

## 整体流程

```mermaid
flowchart LR
  A[飞书群] --> D[(本地数据库)]
  B[X] --> D
  C[公告 / e互动 / 雪球 / SEC] --> D
  Q[实时行情] --> D
  Q --> AN[异动检测]
  D --> J[AI 分级<br/>红黄蓝灰 + 可信度]
  J --> P[推送规则<br/>去重 / 合并 / 防刷屏]
  AN --> P
  P --> W[微信]
  D --> R[早午晚报 / 专报]
  R --> W
  D --> F[三图复盘工作台]
  D --> L[实时看盘台]
  S[AI 切换台] -.选择每个环节用哪家 AI.-> J
  S -.-> R
```

## 常用命令

```bash
.venv/bin/python run.py status                 # 运行状态、今日数据量、额度用量
.venv/bin/python run.py check                  # 逐项检查各来源
.venv/bin/python run.py ask "今天为什么跌？"     # 用最近 3 天的信息回答问题
.venv/bin/python run.py report evening         # 立刻补发一份晚报
.venv/bin/python run.py x-routine              # 生成给 Grok Bot 的搜 X 例行任务说明
tail -f ~/fenghuotai_data/logs/monitor.log     # 看实时日志
```

改了 `config.toml` 或 `keywords.toml` 不用重启，程序会自己重新加载。所有报告也会存一份在 `~/fenghuotai_data/reports/`。

## 常见问题

| 现象 | 处理 |
|---|---|
| 什么都没收到 | `run.py status` 看状态；`cat /tmp/fenghuotai.err.log` 看错误；`run.py test-push` 测微信推送 |
| 收到"飞书登录授权可能已失效" | 双击 `scripts/飞书登录.command`，或终端执行 `lark-cli auth login --recommend` |
| 收到"X 收件箱超过 N 分钟没有收到结果" | 检查负责搜 X 的助手的例行任务和额度 |
| X 文件出现在 `x_inbox/failed` | 格式不对，把文件发给那个助手让它按 `run.py x-routine` 里的格式修正 |
| AI 调用受限 | 打开 AI 切换台看原因；可以在 `config.toml` 的 `[api]` 调整 `requests_per_5h`，或在切换台排一家兜底 |
| 电脑睡着后不推送 | 安装脚本会设置不休眠；用了 `--no-pmset` 的话要自己在"系统设置 → 电池 / 能源"里关掉睡眠 |
| 电脑死机时没人提醒 | 到 healthchecks.io 免费建一个检查，把地址填进 `[health] heartbeat_url` |

## 测试

```bash
python3 tests/run_all.py    # 全部离线测试，不需要密钥（连不上行情网站时会打印"获取失败"，不影响结果）
```

## 目录

```
run.py                 命令入口
config.example.toml    配置示例（复制成 config.toml 再填，config.toml 不会被上传）
keywords.toml          关键词表（示例是工业富联）
monitor/               程序本体：collectors/ 各信息来源，judge 分级，push 推送，reports 报告，
                       fupan 三图复盘，live / stock_live 看盘台，aiswitch / llm AI 切换台，setup 安装向导
monitor/web/           三个页面
deploy/                Mac 安装脚本和开机自启配置
scripts/               双击运行的登录脚本（飞书、雪球、反重力、Devin）
docs/                  详细说明
tests/                 离线测试
AGENTS.md              写给 AI 助手的部署手册
```

## 致谢

- 三图复盘的方法参考抖音博主「马桶思想家」的复盘思路。
- 情绪温度分项和阶段判定借鉴了开源项目 DragonBoard；"数字由程序计算、AI 只写结论"和次日验证借鉴了 vibe-astock。
- 飞书接入使用飞书官方开源的 [lark-cli](https://github.com/larksuite/cli)。

## 免责声明

- 本项目只做信息收集和整理，**不构成任何投资建议**，据此操作风险自负。
- AI 会出错：分级、归因、摘要都可能不准，重要信息请核对原文和公告。
- 请遵守各数据来源的服务条款：飞书群内容只在你自己的电脑上处理，不要外传付费群内容；不要尝试绕过任何网站的反爬或防火墙；用订阅额度调用 AI 前，请确认符合服务商的使用条款。
- 第三方接口随时可能变化或失效，作者不保证可用性。

## 开源协议

[MIT](LICENSE)
