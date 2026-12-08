<div align="center">

<img src="docs/images/banner.png" alt="Fenghuotai · 24/7 AI Equity Intelligence & Market Monitor" width="100%">

<p>
  <a href="https://github.com/lizhilei1988-max/fenghuotai/actions/workflows/tests.yml"><img src="https://github.com/lizhilei1988-max/fenghuotai/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/version-v0.1.1-22d3ee" alt="Version"></a>
  <a href="docs/GROK_INTEGRATION.md"><img src="https://img.shields.io/badge/xAI%20%26%20Grok-Ready-000000?logo=x&logoColor=white" alt="xAI & Grok Ready"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/platform-macOS-111111?logo=apple&logoColor=white" alt="macOS">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-818cf8" alt="MIT License"></a>
  <a href="AGENTS.md"><img src="https://img.shields.io/badge/Agent--Deployable-AGENTS.md-f472b6" alt="Agent Deployable"></a>
</p>

<p><b>English</b> · <a href="README_CN.md">简体中文</a></p>

</div>

**Fenghuotai** (烽火台, *"Beacon Tower"*) is a **local-first, 24/7 AI equity intelligence and market monitoring workstation** designed for individual investors and researchers tracking A-share equities and their global supply chains (e.g., AI server / semiconductor ecosystems).

It aggregates real-time signals from **X (via xAI Responses API `x_search` or Grok Bot inbox)**, **Feishu/Lark groups**, **company filings & investor Q&A**, **SEC EDGAR filings (8-K / 10-Q / 10-K)**, **Xueqiu**, and **10-second live market quotes** into a single local SQLite database. An LLM pipeline grades every item (`🔴 Major` / `🟡 Important` / `🔵 Reference` / `⚪ Noise` + `A–D` source credibility), merges cross-source duplicates, detects intraday price/volume anomalies with AI attribution, pushes urgent alerts to WeChat, and renders three local web dashboards (`127.0.0.1` only).

> [!IMPORTANT]
> This project is for **information organization and research only** — it is **not investment advice**. LLM judgments can be wrong; always verify against primary filings and original sources. The built-in UI and generated reports are currently in Chinese, with full English developer docs and architecture support.

---

## Built with xAI & Grok

Fenghuotai integrates **xAI / Grok** across four layers of its intelligence pipeline (see [docs/GROK_INTEGRATION.md](docs/GROK_INTEGRATION.md) for full details):

1. **Live X Intelligence via xAI Responses API (`x_search`)**: `monitor/llm.py` (`XAI.search`) queries `https://api.x.ai/v1/responses` with native `x_search` tools (`from_date` windowing and `allowed_x_handles` batching) to track breaking supply-chain news, executive commentary, and key industry accounts on X.
2. **xAI API as a First-Class LLM Backend**: Works out-of-the-box with `https://api.x.ai/v1` (OpenAI-compatible) for high-frequency message grading, cross-source event deduplication/escalation, intraday anomaly attribution, and scheduled briefings (morning / midday / close / evening).
3. **Grok Build (`grok`) Read-Only Sandbox & Agentic Deployment**:
   - `monitor/grok_cli.py` wraps the official `grok` CLI in a strict **read-only, tool-disabled sandbox** (`--sandbox read-only`, `--disallowed-tools`, `--no-memory`, `--max-turns 1`, prompt-injection guard) as an optional failover provider in the AI Switchboard.
   - [AGENTS.md](AGENTS.md) provides a turnkey deployment runbook so **Grok Build** (as well as Claude Code, Codex, or Cursor) can install, configure, and verify the entire system automatically.
4. **Grok Bot Structured Inbox Workflow**: `python3 run.py x-routine` generates a schema-bound JSON routine so Grok Bot or any scheduled search agent can drop structured X/tech-news digests into `~/fenghuotai_data/x_inbox/`.

---

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/images/fupan.jpg" alt="Post-close 3-Map Review Dashboard"><p align="center"><b>Post-Close 3-Map Review</b>: Sentiment, Capital Flow & Risk maps</p></td>
    <td width="50%"><img src="docs/images/live.jpg" alt="Intraday Live Market Dashboard"><p align="center"><b>Live Market Dashboard</b>: Intraday sentiment, limit-ups & alerts</p></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/stock.jpg" alt="Single-Stock Live Panel"><p align="center"><b>Stock Panel</b>: Intraday tape, block orders, peer linkages & intel</p></td>
    <td width="50%"><img src="docs/images/ai-switch.jpg" alt="AI Switchboard"><p align="center"><b>AI Switchboard</b>: Per-task provider routing, quotas & failover</p></td>
  </tr>
</table>

<sub>Screenshots use public market data from a historical trading day; private group chats and personal identifiers have been removed.</sub>

---

## Architecture

```mermaid
flowchart LR
  X["X (xAI Responses API x_search<br/>or Grok Bot Inbox)"] --> DB[(Local SQLite DB)]
  FS[Feishu / Lark Groups] --> DB
  FIL["Filings / SSE Q&A<br/>Xueqiu / SEC EDGAR"] --> DB
  Q[10s Live Quotes] --> DB
  Q --> AN[Anomaly Detector]
  DB --> J["LLM Grader (xAI Grok / OpenAI-compat)<br/>4-Tier Priority + A–D Credibility"]
  J --> P["Alert Engine<br/>Dedup / Escalation / Rate-Limit"]
  AN --> P
  P --> W[WeChat via WxPusher]
  DB --> R[Morning / Midday / Close / Evening Reports]
  R --> W
  DB --> F[3-Map Post-Close Workbench]
  DB --> L[Intraday Live Dashboard]
  SW["AI Switchboard<br/>(xAI API / Grok Build CLI / Fallbacks)"] -.Per-task routing & failover.-> J
  SW -.-> R
```

---

## Key Features

- **Multi-Source Ingestion**: X (`xAI x_search` API or Grok Bot inbox), Feishu groups (via official [lark-cli](https://github.com/larksuite/cli) under your own identity), CNINFO/Eastmoney announcements, SSE investor Q&A, 10s live quotes (Tencent + mootdx), Yahoo Finance overseas tickers, Xueqiu, and US SEC EDGAR filings (8-K / 10-Q / 10-K).
- **4-Tier AI Grading + Anti-Miss Audit**: Classifies every message with priority (`🔴/🟡/🔵/⚪`) and credibility (`A–D`), merges duplicate stories across sources and upgrades severity, and runs a daily "noise audit" sampling discarded items to catch false negatives.
- **Real-Time Anomaly Detection & Attribution**: Detects 5-minute sharp moves, intraday ±3%/5%/7% threshold crossings, 3× volume spikes, and CSI 300 divergence, then immediately queries the LLM with recent context to explain the likely catalyst.
- **Deterministic Numbers, AI Conclusions**: In the 3-Map Post-Close Review Dashboard (Sentiment, Capital Flow, Risk), all numerical metrics are computed deterministically in Python while the LLM only synthesizes narrative takeaways.
- **AI Switchboard & Quota Guard**: Route each pipeline stage independently across xAI API or any OpenAI-compatible provider, with 5-hour request budgeting, report reservations, 429 backoff, and automatic failover.
- **Local-First Privacy**: All SQLite databases, API keys, reports, and dashboards (`127.0.0.1:8848`) stay strictly on your local machine.

---

## Quick Start

### Option 1: Deploy with an AI Coding Agent (Recommended)

Point **Grok Build** (or Claude Code, Codex, Cursor) to this repository and say:

> *"Read AGENTS.md in this repo and deploy Fenghuotai on this Mac."*

### Option 2: Manual Setup (macOS, Python 3.11+)

```bash
git clone https://github.com/lizhilei1988-max/fenghuotai.git ~/Documents/fenghuotai
cd ~/Documents/fenghuotai
bash deploy/install.sh                 # create .venv, install deps, generate config.toml, register launchd

# Configure stock, xAI API + live X x_search in one command (or use any OpenAI-compatible endpoint)
.venv/bin/python run.py setup \
  --stock 601138 --name 工业富联 \
  --provider xai --api-key "$XAI_API_KEY" \
  --x-accounts "@nvidia,@xai"

.venv/bin/python run.py draft-profile  # AI-drafted industry knowledge card & keywords
.venv/bin/python run.py setup-feishu   # optional: select Feishu groups to monitor
.venv/bin/python run.py check          # run full health check
.venv/bin/python run.py test-push      # verify WeChat push
.venv/bin/python run.py app            # create desktop app shortcuts for the 3 dashboards
```

Run the **offline test suite** (186 tests across 10 suites, zero API keys or network required):

```bash
python3 tests/run_all.py
```

---

## Documentation

- [docs/GROK_INTEGRATION.md](docs/GROK_INTEGRATION.md) — **xAI & Grok integration guide** (Responses API `x_search`, xAI OpenAI-compatible API, Grok Build read-only sandbox, Grok Bot inbox)
- [README_CN.md](README_CN.md) — Full Chinese README (完整中文说明)
- [AGENTS.md](AGENTS.md) — Automated deployment runbook for AI coding agents
- [docs/信息来源接入.md](docs/信息来源接入.md) — Data source setup guide (Chinese)
- [docs/AI切换台.md](docs/AI切换台.md) — AI Switchboard & quota management (Chinese)
- [docs/开发说明.md](docs/开发说明.md) — Codebase architecture & internals (Chinese)

---

## Roadmap

- [x] Multi-source collectors (X via xAI `x_search` / Grok Bot, Feishu, Filings, Quotes, Xueqiu, SEC EDGAR)
- [x] 4-tier AI grading, cross-source event merging, WeChat push, scheduled briefings
- [x] 3-Map Post-Close Workbench, Live Market Dashboard, AI Switchboard
- [x] Turnkey CLI wizard (`--provider xai`) + `AGENTS.md` agentic deployment + 186 offline tests (including dedicated `tests/test_xai.py`)
- [ ] Structured outputs & native xAI vision OCR for chart/PDF intelligence
- [ ] Multi-stock portfolio monitoring (A-shares, HK, and US equities)
- [ ] Additional notification channels (Telegram, Feishu Bot, Email, Discord)
- [ ] Linux / Windows support and Docker deployment
- [ ] English UI localization for the three web dashboards

---

## Contributing & Security

Contributions, issues, and feature requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).
To report a security issue privately, see [SECURITY.md](SECURITY.md).

## Disclaimer

This software is provided for informational and research purposes only and does **not** constitute investment advice. Always verify AI-generated summaries against primary filings and original sources. Users must comply with the Terms of Service of every connected data source and AI provider, must not redistribute paid group content, and must not bypass anti-scraping protections.

## License

[MIT](LICENSE) © 2026 Fenghuotai contributors
