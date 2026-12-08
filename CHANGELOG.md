# 更新日志

本项目的版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [0.1.1] - 2026-12-07

### 新增与优化

- **一键 xAI 预设（`run.py setup --provider xai`）**：支持 `xai`、`deepseek`、`openai`、`kimi` 服务商预设；选用 `xai` 时自动配置 `https://api.x.ai/v1`、默认 Grok 模型、控制台链接，并默认启用 `[x] mode = "api"` 复用密钥。
- **xAI & Grok 专项离线测试（`tests/test_xai.py`）**：新增 21 项离线测试，覆盖 `--provider xai` 配置写入与参数覆盖、`XAI.search`（`/v1/responses` + `x_search` + `from_date` + 10 账号截断 + 双响应格式解析）、`XApiCollector` 多账号自动分批与去重，以及 `grok_cli.py` 只读沙箱与防提示词注入守卫。
- **文档升级**：`README.md` 升级为英文主文档（中文版移至 `README_CN.md`），新增英文专属集成指南 `docs/GROK_INTEGRATION.md`。

## [0.1.0] - 2026-12-07

首个开源版本。

### 新增

- **信息来源**：飞书群（用户本人身份，通过官方 lark-cli）、X（xAI API / 收件箱 / 关闭三种接法，可单独看关注的账号）、公司公告、上证 e 互动、实时行情（含异动检测）、隔夜外盘、雪球、美国 SEC 公告。
- **AI 分级**：红黄蓝灰四级 + A–D 可信度，事件归并与多源升级，每日噪音抽查，大盘级重大事件兜底推送。
- **推送**：WxPusher 推送到微信，按级别实时推或打包推，每小时上限防刷屏；早报、午报、收盘报、晚报、周末摘要、飞书群整理、雪球整理、专报。
- **三图复盘工作台**：情绪、资金、风险三张地图，重点票候选与次日验证，个人复盘笔记。
- **实时看盘台**：盘中情绪温度、涨跌停与炸板分时、高标监控、盘中提醒，个股专区（分时、大单、主力资金、关键点位、联动看板）。
- **AI 切换台**：每个环节的 AI 首选与兜底顺序，额度用完自动切换，用量统计；默认接任何 OpenAI 兼容接口，反重力 / Grok / Devin 命令行可选。
- **安装与部署**：`run.py setup` 安装向导（支持参数一次给齐）、`setup-feishu` 选群、`draft-profile` 让 AI 起草行业知识卡和关键词、`x-routine` 生成 X 例行任务说明、`app` 生成桌面图标；给 AI 助手的部署手册 AGENTS.md。
- **测试**：165 项离线测试，GitHub Actions 自动运行。

[0.1.0]: https://github.com/lizhilei1988-max/fenghuotai/commits/main
