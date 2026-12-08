# AGENTS.md · 给 AI 助手的部署手册

你（AI 编程助手）读到这里，说明用户想让你在 TA 的 Mac 上部署「烽火台」。按下面的步骤做，每一步都有检查点。
**能自己跑的命令就自己跑，不要让用户手动操作**；只有登录授权（飞书、雪球等）和输入密码这类必须本人完成的事才请用户做。
全程用用户的语言（默认中文）沟通，少用技术词：讲清楚做了什么、需要 TA 做什么。

---

## 0. 先确认环境

- 必须是 macOS（`uname` 输出 `Darwin`）。不是 Mac 就告诉用户目前只支持 Mac，到此为止。
- Python 3.11 以上：`python3 --version`。没有就 `brew install python@3.12`（没有 Homebrew 先装 https://brew.sh ，需要用户输入开机密码）。
- 要接飞书群还需要 Node.js：`node --version`，没有就 `brew install node`。
- 项目放在用户的"文稿"里：`~/Documents/fenghuotai`（用户指定了别的位置就照用户说的）。

## 1. 一次性向用户收集信息

**开始前把需要的东西一次问清楚**，不要做一步问一步。下面是要问的清单，可选项告诉用户"不需要可以跳过"：

| 必填 | 项目 | 说明 |
|---|---|---|
| ✅ | 股票代码和名称 | 如 `600519 贵州茅台`。只支持一只 |
| ✅ | AI 接口：服务商、API key、模型名 | 任何兼容 OpenAI 格式的服务。常见：DeepSeek（`https://api.deepseek.com`）、Kimi 开放平台（`https://api.moonshot.cn/v1`）、通义千问（`https://dashscope.aliyuncs.com/compatible-mode/v1`）、智谱（`https://open.bigmodel.cn/api/paas/v4`）、OpenAI（`https://api.openai.com/v1`）。模型名以服务商官网当前公布的为准，拿不准就上官网查 |
| ✅ | WxPusher 的 appToken 和 UID | 推送到微信用。没有的话让用户到 https://wxpusher.zjiecode.com 注册应用（拿 appToken），再用微信扫码关注这个应用（拿 UID） |
| 可选 | 飞书群 | 要不要接；接的话要用户本人在浏览器里登录授权一次 |
| 可选 | X | 三选一：`api`（用户自己的 xAI API key，按量付费）/ `inbox`（用户有 Grok Bot 之类能定时搜索的助手）/ `off`。另外可以问 TA 想重点看哪些 X 账号 |
| 可选 | 是否允许改电脑的休眠设置 | 安装脚本会把 Mac 设成不睡眠（需要开机密码）。不同意就加 `--no-pmset` |
| 可选 | 持仓情况 | 只用于开盘 / 收盘分析的措辞，例如"持仓不变、不做 T"。不想说就不填 |

**密钥只写进 `config.toml`，不要复述到对话里、不要写进别的文件、不要提交到 git。**

## 2. 下载和安装

```bash
git clone https://github.com/lizhilei1988-max/fenghuotai.git ~/Documents/fenghuotai
cd ~/Documents/fenghuotai
bash deploy/install.sh            # 用户不同意改休眠设置就加 --no-pmset
```

脚本会：建 `.venv`、装依赖、从 `config.example.toml` 生成 `config.toml`、设置不休眠（要开机密码，这一步请用户在终端里输入）、注册开机自启 `~/Library/LaunchAgents/com.fenghuotai.monitor.plist` 并启动。

如果你的终端没法让用户输入 sudo 密码：先用 `bash deploy/install.sh --no-pmset`，最后告诉用户自己执行一次
`sudo pmset -a sleep 0 disksleep 0 powernap 0` 或在"系统设置 → 电池 / 能源"里关掉睡眠。

**检查点**：`ls .venv/bin/python config.toml` 都存在；`launchctl list | grep fenghuotai` 有一行。

## 3. 写基本配置（一条命令，不需要交互）

```bash
.venv/bin/python run.py setup \
  --stock 600519 --name 贵州茅台 \
  --api-base https://api.deepseek.com --api-model deepseek-chat --api-key "<用户的key>" --api-name DeepSeek \
  --wx-token "<appToken>" --wx-uid "<UID>" \
  --x-mode off
```

- X 用 api 接法：`--x-mode api --xai-key "<xAI key>"`，可加 `--x-accounts @a,@b` 和 `--x-topics "关键词一句话"`。
- X 用收件箱接法：`--x-mode inbox`，然后运行 `.venv/bin/python run.py x-routine`，把输出整段交给用户，请 TA 粘贴到 Grok Bot（或其他助手）里设成例行任务。
- 其他设置直接改 `config.toml`（有中文注释）。改的时候保留注释，改完运行 `python3 -c "import tomllib;tomllib.load(open('config.toml','rb'))"` 确认格式没坏。

## 4. 写这只股票的"行业知识卡"和关键词（换股票必做）

仓库里的示例是工业富联。用户盯别的股票时：

```bash
.venv/bin/python run.py draft-profile
```

它会用上一步配置的 AI 起草 `config.toml` 的 `[stock]`（知识卡、板块、分级例子）、`[x] search_topics`，并重写 `keywords.toml`（旧的备份成 `keywords.toml.bak`）。

**然后你要亲自检查一遍**：知识卡里的公司、业务、上下游、同业是否正确、是否过时（可以上网查证），关键词表里有没有太泛的词（比如单独一个"AI""芯片"会让太多消息被标成优先）。知识卡写得越具体，分级越准。

再按这只股票改这几处（都在 `config.toml`）：
- `[quotes.benchmarks]`：对比基准 ETF，选和这只股票相关的板块 ETF
- `[overseas] symbols`：海外关联标的（雅虎财经代码），没有就留几个大盘指数
- `[peers]`：实时看盘台的联动名单（同业 A 股、东财板块代码、美股代码），不填看盘台的联动区就是空的
- `[calendar] monthly`：每月固定的事（示例里是"鸿海每月初公布营收"，换股票后删掉或换成相关的）
- `[sec]`：只有美国有关联公司时才打开，打开前必须填 `user_agent`（用户的名字和邮箱）

## 5. 接飞书群（用户要的话）

飞书用的是飞书官方命令行 lark-cli，以**用户本人的身份**读 TA 加入的群（付费群进不了机器人）。

1. 安装：`npx -y @larksuite/cli@latest install`，然后确认 `lark-cli --version`（找不到时看 `~/.lark-cli-npm/bin/lark-cli`）。
2. 绑定应用：`lark-cli config init` 是交互式的。有两种方式：
   - 让用户双击 `scripts/飞书登录.command`，它会一步步带用户完成绑定、授权、选群（最省事）。
   - 或者你在后台运行 `lark-cli config init --new`，把它给出的授权链接发给用户，请用户在浏览器里打开完成。
3. 授权：`lark-cli auth login --recommend`（会打开浏览器，用户点"授权"），完成后 `lark-cli auth status` 确认。
4. 选群：
   ```bash
   .venv/bin/python run.py setup-feishu                 # 先列出所有群
   .venv/bin/python run.py setup-feishu --match 研究,纪要  # 按群名关键词选
   .venv/bin/python run.py setup-feishu --chats oc_xxx,oc_yyy --trusted "张三,李四"
   ```
   把列出的群名给用户看，问 TA 要监控哪几个，再用 `--chats` 写进去。`--trusted` 是群里可信度高的发言人。

详细说明见 [docs/信息来源接入.md](docs/信息来源接入.md)。

## 6. 检查和收尾

```bash
.venv/bin/python run.py check        # 逐项检查；⚪ 表示没启用（正常），❌ 要处理
.venv/bin/python run.py test-push    # 让用户确认微信收到了测试消息
.venv/bin/python run.py app          # 桌面上生成三个图标：三图复盘工作台、实时看盘台、AI切换台
.venv/bin/python run.py status       # 看运行状态
tail -n 50 ~/fenghuotai_data/logs/monitor.log   # 没有 ERROR 就好
```

- 配置文件改了不用重启，程序会在一两分钟内自动用新配置重启（由 launchd 拉起）。
- 第一次判断消息、出报告要等到有新消息或到了报告时间。想马上看效果：`.venv/bin/python run.py report evening`。
- 最后用一段话告诉用户：装好了什么、每天几点会收到什么、三个桌面图标怎么用、哪些可选功能还没开（雪球、SEC、tushare、可选本地 CLI 后端）。

## 7. 可选功能（用户问到再开）

- **雪球**：有反爬。让用户双击 `scripts/雪球浏览器登录.command` 登录，脚本会自动测试并打开。**不要尝试绕过雪球的防火墙。**
- **tushare 增强数据**：用户有 tushare token 就填 `[tushare] token`，三图复盘会多出涨停原因、游资明细等。部分接口需要较高积分。
- **可选本地 CLI 后端（Grok Build 命令行 / 反重力 / Devin）**：见 [docs/AI切换台.md](docs/AI切换台.md) 与 [docs/GROK_INTEGRATION.md](docs/GROK_INTEGRATION.md)。默认关闭，推荐优先使用按量付费的官方 API（如 xAI API `https://api.x.ai/v1`）；启用任何 CLI 后端前要提醒用户确认符合服务商条款。
- **外部心跳**：到 healthchecks.io 建一个 5 分钟周期的检查，地址填 `[health] heartbeat_url`，电脑死机或断网时由它提醒用户。

## 8. 规矩（必须遵守）

- `config.toml`、数据文件夹 `~/fenghuotai_data`、`*.db` 里有密钥和群聊内容：**不要提交、不要上传、不要贴到对话里**。
- 只做信息整理，**不要给买卖、加减仓建议**。
- 不要绕过任何网站的反爬、验证码或防火墙。
- 飞书付费群的内容只在用户本机处理，不要外传。
- 不要修改用户电脑上与本项目无关的设置。

## 9. 部署后怎么远程帮用户操作

程序每隔几秒会看一下 `~/fenghuotai_data/fupan/_request.json`，执行白名单里的任务，结果写到同目录的 `_result.json`。
你可以写入这些 JSON 来操作（一次一个）：

| 请求 | 作用 |
|---|---|
| `{"task":"ai_status"}` | 看 AI 切换台的状态 |
| `{"task":"ai_set","op":{"action":"primary","task":"judge","provider":"kimi"}}` | 把某个环节的首选改成某家。环节：judge / report / deep / fupan / fii_open / fii_close / vision；AI：kimi（通用 API）/ agy / grok / devin。其他操作（停用、恢复、调整顺序）见 `monitor/aiswitch.py` 的 `apply` |
| `{"task":"fupan","lhb":true,"narrate":true}` | 重跑当天三图复盘（要在北京时间当天 24 点前） |
| `{"task":"fii_open"}` / `{"task":"fii_close"}` | 立刻写开盘初稿 / 收盘分析 |
| `{"task":"make_app","kind":"ai"}` | 重新生成某个桌面图标（fupan / live / ai） |
| `{"task":"notify","key":"agent","text":"内容"}` | 有急事时推一条【系统】消息到用户微信（同一个 key 6 小时内只推一次） |
| `{"task":"netdiag"}` | 网络诊断（只读） |

完整列表见 `monitor/scheduler.py` 的 `handle_requests`。

## 10. 出问题时先看这里

| 现象 | 原因 | 处理 |
|---|---|---|
| `check` 里 AI 调用失败、HTTP 401 | key 错了或没开通 | 让用户到服务商控制台确认 key 和余额 |
| AI 返回 400 提到 max_tokens | 输出上限超过服务商允许范围 | 程序会自动改小；也可以把 `[api] max_output_tokens` 改小 |
| 某些模型报 temperature 不支持 | 模型固定了 temperature | `[api] no_temperature = true` |
| 飞书大量拉取失败、推【系统】登录提醒 | lark-cli 登录过期 | 请用户双击 `scripts/飞书登录.command`，或 `lark-cli auth login --recommend` |
| launchd 下找不到 lark-cli | 开机自启的 PATH 里没有它 | 在 `[feishu] cli` 填完整路径（`setup-feishu` 会自动记下） |
| 网络连不上飞书 | 代理设置问题 | 双击 `scripts/网络诊断.command`（只读）看输出 |
| 巨潮公告 403 | 巨潮拦截 | 程序已自动改用东方财富，不用管 |
| 日志时间和北京时间对不上 | 电脑不在北京时区 | 正常：日志用本机时间，报告和任务按北京时间 |
| 什么都没推 | 服务没起来或 dry_run | `launchctl list \| grep fenghuotai`；`cat /tmp/fenghuotai.err.log`；确认 `[general] dry_run = false` |

代码结构和开发说明见 [docs/开发说明.md](docs/开发说明.md)。改代码后运行 `python3 tests/run_all.py`，全部通过再交付。
