# xAI & Grok Integration Guide

Fenghuotai uses **xAI / Grok** across four complementary integration points — from real-time X intelligence gathering to high-throughput event grading and agentic deployment.

## 1. Real-Time X Intelligence via xAI Responses API (`x_search`)

**Implementation:** `monitor/llm.py` (`class XAI`) and `monitor/collectors/x_source.py` (`class XApiCollector`)

When `[x] mode = "api"` is enabled in `config.toml`, Fenghuotai calls the official xAI Responses API endpoint (`https://api.x.ai/v1/responses`) with the native `x_search` tool:

- **Topic Search:** Queries X for high-signal posts matching your stock's supply chain, peers, and macro catalysts within a sliding time window (`from_date`).
- **Curated Handle Monitoring:** Automatically batches your watched X accounts (`allowed_x_handles`, 10 handles per request per xAI API limits) to track primary executives, analysts, and official company accounts.
- **Structured Ingestion:** Enforces a strict JSON schema (`id`, `url`, `author`, `time`, `text`, `why`), deduplicates against SQLite, and routes items directly into the 4-tier AI grading pipeline.

### Configuration (`config.toml`)

```toml
[x]
mode = "api"
xai_api_key = "xai-..."
xai_model = "grok-4.7"
search_topics = "NVIDIA, GB300, Rubin, Foxconn, AI server, CoWoS, HBM"
accounts = ["@nvidia", "@xai"]
trusted_handles = ["@nvidia"]
```

Or configure in one command:

```bash
.venv/bin/python run.py setup --x-mode api --xai-key "$XAI_API_KEY" --x-accounts "@nvidia,@xai"
```

---

## 2. xAI API as Primary LLM Backend (OpenAI-Compatible)

**Implementation:** `monitor/llm.py` (`Kimi` OpenAI-compatible client & `AIRouter`)

Fenghuotai's core intelligence stages — message grading, cross-source event merging, intraday anomaly attribution, daily noise audit, and scheduled briefings — work directly with xAI's OpenAI-compatible Chat Completions API:

```toml
[api]
name = "xAI Grok"
base_url = "https://api.x.ai/v1"
model = "grok-4.7"
api_key = "xai-..."
link = "https://console.x.ai/"
temperature = 0.2
max_output_tokens = 8000
requests_per_5h = 250
report_reserve = 30
```

Built-in reliability & cost controls:
- **Adaptive Batching:** Automatically increases grading batch size and intervals as 5-hour quota utilization rises.
- **Report Reservation:** Reserves call budget for scheduled morning/midday/close/evening briefings so high-volume chat bursts never starve core reports.
- **429 Rate-Limit Backoff:** Detects HTTP 429 responses, records token throughput, pauses briefly, and fails over cleanly via the AI Switchboard.

---

## 3. Grok Build (`grok`) Read-Only Sandbox Backend & Agentic Deployment

**Implementation:** `monitor/grok_cli.py`, `monitor/aiswitch.py`, `AGENTS.md`

### Agentic Deployment with Grok Build
[AGENTS.md](../AGENTS.md) is written as an executable runbook for coding agents. Developers using **Grok Build** can point it at this repository to automate environment setup, dependency checks, configuration wizard execution, and offline verification.

### Read-Only Sandboxed CLI Failover (Optional, Disabled by Default)
For developers who also wish to wire the official `grok` CLI as an optional failover provider in the AI Switchboard (`[grok_cli] enabled = true`), `monitor/grok_cli.py` enforces defense-in-depth isolation against prompt injection from untrusted market chatter:

- Runs in an empty isolated working directory (`~/fenghuotai_data/grok_work`).
- Probes and caches the strictest supported read-only flags (`--sandbox read-only`, `--disallowed-tools Bash,Edit,Write,Read,Grep,Glob,WebFetch,WebSearch,Agent`, `--disable-web-search`, `--no-memory`, `--no-subagents`, `--no-plan`, `--max-turns 1`, `--permission-mode dontAsk`).
- Sets `GROK_WEB_FETCH=0` and wraps external data with an explicit text-only system guard.
- Enforces configurable daily call caps in the AI Switchboard to protect shared developer pools.

> **Compliance Note:** Always ensure automated usage of any CLI or API provider complies with the provider's current Terms of Service. Using the official pay-as-you-go xAI API (`https://api.x.ai/v1`) is recommended for continuous 24/7 production workloads.

---

## 4. Grok Bot Scheduled Inbox Workflow

**Implementation:** `monitor/collectors/x_source.py` (`class XInboxCollector`) and `run.py x-routine`

If you prefer scheduled X research via **Grok Bot**, enable inbox mode:

```bash
.venv/bin/python run.py setup --x-mode inbox
.venv/bin/python run.py x-routine
```

`run.py x-routine` outputs a tailored instruction block containing your watch topics, target X handles, local inbox path (`~/fenghuotai_data/x_inbox/`), and expected JSON schema. Fenghuotai polls the inbox every 1–5 minutes during trading hours, ingests valid files into `processed/`, quarantines malformed files into `failed/`, and sends a health alert if the feed goes stale.
