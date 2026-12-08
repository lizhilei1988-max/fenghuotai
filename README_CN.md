<div align="center">

<img src="docs/images/banner.png" alt="烽火台 · A 股个股实时情报监控与推送" width="100%">

<p>
  <a href="https://github.com/lizhilei1988-max/fenghuotai/actions/workflows/tests.yml"><img src="https://github.com/lizhilei1988-max/fenghuotai/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/version-v0.1.0-22d3ee" alt="Version"></a>
  <a href="docs/GROK_INTEGRATION.md"><img src="https://img.shields.io/badge/xAI%20%26%20Grok-Ready-000000?logo=x&logoColor=white" alt="xAI & Grok Ready"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/platform-macOS-111111?logo=apple&logoColor=white" alt="macOS">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-818cf8" alt="MIT License"></a>
  <a href="AGENTS.md"><img src="https://img.shields.io/badge/AI%20%E5%8F%AF%E4%B8%80%E9%94%AE%E9%83%A8%E7%BD%B2-AGENTS.md-f472b6" alt="AI 可一键部署"></a>
</p>

<p><a href="README.md">English</a> · <b>简体中文</b></p>

</div>

**烽火台**帮你盯住一只 A 股：**24 小时**把散落在飞书付费群、X（推特）、公司公告、上证 e 互动、雪球和实时行情里的消息收拢到一起，交给 AI 逐条分级（🔴 重大 / 🟡 重要 / 🔵 参考 / ⚪ 噪音），重要的**第一时间推到你的微信**。每天自动出早报、午报、收盘报、晚报；收盘后生成「三图复盘工作台」，盘中有「实时看盘台」，用哪家 AI 在「AI 切换台」里点一下就能换。

像烽火台一样：站在高处盯着动静，一有情况立刻点火传信。

> [!IMPORTANT]
> 本项目只做信息整理，**不构成任何投资建议**。AI 的判断可能出错，重要信息请以公告和原文为准。

## 截图

<table>
  <tr>
    <td width="50%"><img src="docs/images/fupan.jpg" alt="三图复盘工作台"><p align="center"><b>三图复盘工作台</b>：情绪、资金、风险三张地图</p></td>
    <td width="50%"><img src="docs/images/live.jpg" alt="实时看盘台"><p align="center"><b>实时看盘台</b>：盘中情绪温度、涨跌停分时、提醒</p></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/stock.jpg" alt="个股专区"><p align="center"><b>个股专区</b>：分时、主力资金、关键点位、相关消息</p></td>
    <td width="50%"><img src="docs/images/ai-switch.jpg" alt="AI 切换台"><p align="center"><b>AI 切换台</b>：每个环节用哪家 AI、额度用量</p></td>
  </tr>
</table>

<sub>截图使用的是某个交易日的公开行情数据；群聊内容和个人信息已去掉，部分文字为演示内容。</sub>

## 目录

- [功能特点](#功能特点)
- [快速开始](#快速开始)
- [它每天给你什么](#它每天给你什么)
- [信息来源](#信息来源)
- [三个桌面工具](#三个桌面工具)
- [换成你想盯的股票](#换成你想盯的股票)
- [整体流程](#整体流程)
- [常用命令](#常用命令)
- [常见问题](#常见问题)
- [路线图](#路线图)
- [参与贡献](#参与贡献)
- [致谢](#致谢) · [免责声明](#免责声明) · [开源协议](#开源协议)

## 功能特点

- 📡 **多源采集，接你自己的账号**：飞书群用你本人的飞书账号读你加入的群（付费群也行），X 用你自己的 xAI key 或 Grok Bot，公告、e 互动、实时行情、雪球、美国 SEC 公告都能接。
- 🧠 **AI 分级，不漏不吵**：每条消息定红黄蓝灰四级和 A–D 可信度，同一件事多个来源会自动归并、升级；还有每日"噪音抽查"防漏判。
- 📲 **该推的马上推**：红色立刻单条推到微信、附 AI 深度分析；黄色盘中立刻推、盘后打包；每小时有推送上限，不会刷屏。大盘级重大事件（国常会、国家队等）即使和个股无关也会推。
- 📈 **股价异动自动找原因**：5 分钟急涨急跌、日内越过 3% / 5% / 7%、放量、跑输大盘，都会结合当时的消息推给你。
- 🗺️ **三图复盘工作台**：收盘后把盘面整理成情绪、资金、风险三张地图，数字全部由程序计算，AI 只写结论。
- 👀 **实时看盘台**：盘中每分钟更新情绪温度、涨跌停与炸板、高标、板块，个股专区每 15 秒刷新。
- 🔀 **AI 切换台**：默认支持 xAI API (`https://api.x.ai/v1`) 及任何兼容 OpenAI 格式的接口（DeepSeek、Kimi、通义千问、智谱、OpenAI……），也支持在只读沙箱中接入 Grok Build CLI 等可选本地命令行后端作为兜底；额度用完自动换下一家。详见 [docs/GROK_INTEGRATION.md](docs/GROK_INTEGRATION.md)。
- 🤖 **AI 可以直接帮你部署**：仓库里有写给 AI 助手的部署手册 [AGENTS.md](AGENTS.md)，把链接发给它就行。
- 🔒 **数据只在你自己电脑上**：消息、数据库、密钥都存在本机，网页只开在 127.0.0.1。

## 快速开始

### 方式一：让 AI 帮你部署（推荐）

把仓库链接 `https://github.com/lizhilei1988-max/fenghuotai` 发给你的 AI 编程助手（Grok Build、Claude Code、Codex、Cursor 等能在你电脑上执行命令的助手），对它说：

> 读一下这个项目的 AGENTS.md，帮我在这台 Mac 上部署好。

它会按 [AGENTS.md](AGENTS.md) 一步步装好，过程中只会找你要这几样东西：

| 要准备的 | 用来做什么 | 哪里拿 |
|---|---|---|
| 想盯的股票 | 代码和名称，如 600519 贵州茅台 | — |
| 一个 AI 接口的 API key | 给消息分级、写报告 | xAI (`api.x.ai/v1`)、DeepSeek、Kimi、通义千问、智谱、OpenAI 等任选 |
| WxPusher 的 appToken 和 UID | 推送到微信 | [wxpusher.zjiecode.com](https://wxpusher.zjiecode.com) 免费注册 |
| 你的飞书群（可选） | 读你加入的群里的消息 | 用你自己的飞书账号登录授权，勾选要监控的群 |
| 你的 X（可选） | 搜 X 上的相关帖子、看你关注的账号 | 自己的 xAI API key，或让 Grok Bot 定时搜索 |

### 方式二：自己动手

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

需要 **macOS** 和 **Python 3.11+**（`brew install python@3.12`）。接飞书群还需要 Node.js（`brew install node`）。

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

## 信息来源

| 来源 | 怎么接 | 默认 |
|---|---|---|
| 飞书群 | 用你自己的飞书账号（官方命令行 [lark-cli](https://github.com/larksuite/cli)）读你加入的群，含图片和 PDF | 关，运行 `setup-feishu` 后打开 |
| X | 三选一：自己的 xAI API key / Grok Bot 等助手定时交结果 / 不接 | 不接 |
| 公司公告、e 互动 | 巨潮、东方财富、上证 e 互动公开页面 | 开 |
| 实时行情 | 腾讯行情、通达信（mootdx），每 10 秒，带异动检测 | 开 |
| 隔夜外盘 | 雅虎财经 | 开 |
| 雪球 | 个股讨论，需要登录 | 关 |
| 美国 SEC 公告 | 美国大客户 / 同业的 8-K、10-Q、10-K | 关 |
| tushare | 涨停原因、游资明细等增强数据，填你自己的 token | 关 |

详细步骤见 [docs/信息来源接入.md](docs/信息来源接入.md)。

## 三个桌面工具

运行 `python3 run.py app` 后桌面上会有三个图标，双击打开独立窗口（网页只在本机 127.0.0.1 上，不对外）：

- **三图复盘工作台**：每个交易日收盘后，按"情绪、资金、风险"三张地图整理盘面——情绪温度、涨跌停与连板梯队、成交额前 20、板块资金、龙虎榜与游资、跌停与亏钱效应，再加重点票候选、明日观察清单和你自己的复盘笔记。复盘思路参考了抖音博主「马桶思想家」的三图复盘法。
- **实时看盘台**：盘中每分钟更新市场情绪、异动和提醒；个股专区每 15 秒刷新行情、大单、关联股联动、相关消息。看盘台本身不调用 AI。
- **AI 切换台**：每个环节用哪家 AI、按什么顺序兜底，点一下就切换，立刻生效。详见 [docs/AI切换台.md](docs/AI切换台.md)。

为了省额度，复盘工作台和看盘台只在你打开页面时才补数据。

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

代码结构和设计说明见 [docs/开发说明.md](docs/开发说明.md)。

## 常用命令

```bash
.venv/bin/python run.py status                 # 运行状态、今日数据量、额度用量
.venv/bin/python run.py check                  # 逐项检查各来源
.venv/bin/python run.py ask "今天为什么跌？"     # 用最近 3 天的信息回答问题
.venv/bin/python run.py report evening         # 立刻补发一份晚报
.venv/bin/python run.py x-routine              # 生成给 Grok Bot 的搜 X 例行任务说明
.venv/bin/python run.py --version              # 查看版本
tail -f ~/fenghuotai_data/logs/monitor.log     # 看实时日志
```

改了 `config.toml` 或 `keywords.toml` 不用重启，程序会自己重新加载。所有报告也会存一份在 `~/fenghuotai_data/reports/`。

## 常见问题

<details>
<summary><b>什么都没收到？</b></summary>

`run.py status` 看状态；`cat /tmp/fenghuotai.err.log` 看错误；`run.py test-push` 测微信推送；确认 `config.toml` 里 `dry_run = false`。
</details>

<details>
<summary><b>收到"飞书登录授权可能已失效"？</b></summary>

双击 `scripts/飞书登录.command`，或终端执行 `lark-cli auth login --recommend`。
</details>

<details>
<summary><b>一定要用飞书和 X 吗？</b></summary>

不用。只接公告、e 互动和实时行情也能跑，飞书和 X 都是可选的。
</details>

<details>
<summary><b>AI 费用大概多少？</b></summary>

主要花在逐条判断消息上，用量取决于你接了多少群和多活跃。程序自带额度管家：可以设每 5 小时最多调用多少次，额度紧张时自动加大打包、拉长间隔。建议先用便宜的模型跑几天，在 AI 切换台里看实际用量再调整。
</details>

<details>
<summary><b>电脑睡着了 / 死机了怎么办？</b></summary>

安装脚本会把 Mac 设成不睡眠（用了 `--no-pmset` 的话要自己在系统设置里关掉睡眠）。电脑死机时程序没法自己报警，可以到 healthchecks.io 免费建一个检查，把地址填进 `[health] heartbeat_url`。
</details>

<details>
<summary><b>支持 Windows / Linux 吗？</b></summary>

暂时只支持 macOS（开机自启用 launchd，图片识字用 macOS 自带的文字识别）。核心程序是纯 Python，Linux 上可以手动 `python run.py run`，但没有正式测试。欢迎贡献其他平台的支持。
</details>

更多见 [AGENTS.md 第十节](AGENTS.md#10-出问题时先看这里)。

## 路线图

- [x] 飞书群 / X / 公告 / e 互动 / 行情 / 雪球 / SEC 多源采集
- [x] AI 分级、事件归并、微信推送、早午晚报
- [x] 三图复盘工作台、实时看盘台、AI 切换台
- [x] 安装向导 + 给 AI 助手的部署手册
- [ ] 同时盯多只股票
- [ ] 更多推送渠道（Telegram、飞书机器人、邮件）
- [ ] Linux / Windows 支持、Docker 部署
- [ ] 港股、美股

有想法欢迎在 [Issues](https://github.com/lizhilei1988-max/fenghuotai/issues) 里提。

## 参与贡献

欢迎提 Issue 和 Pull Request！开始之前请读一下 [CONTRIBUTING.md](CONTRIBUTING.md)。发现安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

```bash
python3 tests/run_all.py    # 全部离线测试，不需要任何密钥
```

## 致谢

- 三图复盘的方法参考抖音博主「马桶思想家」的复盘思路。
- 情绪温度分项和阶段判定借鉴了开源项目 DragonBoard；"数字由程序计算、AI 只写结论"和次日验证借鉴了 vibe-astock。
- 飞书接入使用飞书官方开源的 [lark-cli](https://github.com/larksuite/cli)；行情数据来自东方财富、腾讯行情、通达信（[mootdx](https://github.com/mootdx/mootdx)）等公开接口。

## 免责声明

- 本项目只做信息收集和整理，**不构成任何投资建议**，据此操作风险自负。
- AI 会出错：分级、归因、摘要都可能不准，重要信息请核对原文和公告。
- 请遵守各数据来源与 AI 服务商的服务条款：飞书群内容只在你自己的电脑上处理，不要外传付费群内容；不要尝试绕过任何网站的反爬或防火墙；持续 24/7 运行推荐优先使用官方按量付费 API（如 xAI API），启用任何本地 CLI 后端前请确认符合对应服务商的使用条款。
- 第三方接口随时可能变化或失效，作者不保证可用性。

## 开源协议

[MIT](LICENSE) © 2026 烽火台 fenghuotai contributors
