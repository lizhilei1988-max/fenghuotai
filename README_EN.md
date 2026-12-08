<div align="center">

<img src="docs/images/banner.png" alt="Fenghuotai · A-share stock intel monitor" width="100%">

<p>
  <a href="https://github.com/lizhilei1988-max/fenghuotai/actions/workflows/tests.yml"><img src="https://github.com/lizhilei1988-max/fenghuotai/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <img src="https://img.shields.io/badge/version-v0.1.0-22d3ee" alt="Version">
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/platform-macOS-111111?logo=apple&logoColor=white" alt="macOS">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-818cf8" alt="MIT License"></a>
</p>

<p><a href="README.md">中文</a> · <b>English</b></p>

</div>

**Fenghuotai** (烽火台, "beacon tower") watches one China A-share stock around the clock. It pulls messages from your Feishu (Lark) groups, X, company announcements, the SSE investor Q&A platform, Xueqiu and live market data into one local database, has an LLM grade every message (🔴 major / 🟡 important / 🔵 reference / ⚪ noise, plus an A–D credibility score), and pushes what matters to your WeChat right away. It also writes morning, midday, close and evening reports, builds a post-close "three maps" review dashboard, and runs a live intraday dashboard.

> [!IMPORTANT]
> This project organizes information only. It is **not investment advice**. The UI, reports and docs are in Chinese.

## Screenshots

| Post-close review dashboard | Live market dashboard |
|---|---|
| ![review](docs/images/fupan.jpg) | ![live](docs/images/live.jpg) |
| **Stock panel** | **AI switchboard** |
| ![stock](docs/images/stock.jpg) | ![ai](docs/images/ai-switch.jpg) |

## Highlights

- **Bring your own sources**: read the Feishu groups *you* belong to (via the official [lark-cli](https://github.com/larksuite/cli), as yourself), search X with your own xAI key or let Grok Bot drop results into an inbox folder, plus announcements, live quotes, Xueqiu and SEC filings.
- **LLM grading with dedup and escalation**: the same story from several sources is merged into one event and upgraded; a daily audit samples "noise" to catch misses.
- **Push to WeChat** (via WxPusher) with rate limits so you are not spammed; market-wide policy events are pushed even if unrelated to your stock.
- **Price anomaly detection** (fast moves, threshold crossings, volume spikes, divergence from CSI 300) with an AI-written likely cause.
- **AI switchboard**: any OpenAI-compatible API (DeepSeek, Kimi, Qwen, Zhipu, OpenAI…) by default; optional subscription CLIs as fallbacks; automatic failover when a quota runs out.
- **Deployable by an AI agent**: [AGENTS.md](AGENTS.md) is a step-by-step runbook for coding agents.
- **Local-first**: data, keys and dashboards stay on your machine (127.0.0.1 only).

## Quick start

Give the repo link to an AI coding agent that can run commands on your Mac (Claude Code, Codex, Cursor…) and say: *"Read AGENTS.md in this repo and deploy it on this Mac."*

Or by hand (macOS, Python 3.11+):

```bash
git clone https://github.com/lizhilei1988-max/fenghuotai.git ~/Documents/fenghuotai
cd ~/Documents/fenghuotai
bash deploy/install.sh
.venv/bin/python run.py setup           # stock, AI API, WeChat push, X mode
.venv/bin/python run.py draft-profile   # let the AI draft the stock's knowledge card and keywords
.venv/bin/python run.py setup-feishu    # optional: pick Feishu groups
.venv/bin/python run.py check
```

You will need: a stock code, an API key for any OpenAI-compatible LLM, and a [WxPusher](https://wxpusher.zjiecode.com) app token + UID. Feishu and X are optional.

## Docs (Chinese)

- [AGENTS.md](AGENTS.md) — deployment runbook for AI agents
- [docs/信息来源接入.md](docs/信息来源接入.md) — connecting Feishu, X and other sources
- [docs/AI切换台.md](docs/AI切换台.md) — the AI switchboard
- [docs/开发说明.md](docs/开发说明.md) — architecture and development

## Contributing

Issues and PRs are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). Run the offline test suite with `python3 tests/run_all.py` (no keys needed).

## Disclaimer

For information purposes only; not investment advice. LLM output can be wrong — verify against original sources. Respect the terms of every data source; do not redistribute paid group content or bypass anti-scraping measures.

## License

[MIT](LICENSE)
