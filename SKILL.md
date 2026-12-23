---
name: research-radar
description: Set up, customize, test, and run Research Radar — an automated research & tech news monitor with custom topics/sources (ArXiv/RSS/Web), OpenAI-compatible/Anthropic/Ollama LLM summarization, Obsidian LLM Wiki sync, multi-channel notifications (Feishu/WeCom/WeChat/Email/Telegram), and cross-platform scheduling. Use when the user wants to install, configure, troubleshoot, or run automated daily research/AI digests on their machine.
---

# Research Radar Agent Skill

Use this skill when helping a user install, configure, verify, or customize **Research Radar** on their device through natural conversation.

For the full reference of configuration options, webhook acquisition guides, and error troubleshooting, read [AGENT_SETUP.md](AGENT_SETUP.md) in the repository root.

## Golden Safety Rules

1. **NEVER write secrets into `config.yaml` or commit `.env`.** Every API key, webhook URL, bot token, and password MUST go into `.env` (with `chmod 600 .env` on macOS/Linux) and be referenced via `*_env` fields in `config.yaml`.
2. **Always dry-run before live notifications.** Run `research-radar test` (default dry-run) and `research-radar run --dry-run` before sending a real message to any chat group.
3. **Never overwrite an existing working schedule or legacy scripts** (`fetch_ai_news.py`, `build_post.py`) unless the user explicitly asks to migrate or replace them.

## Step-by-Step Conversational Setup Procedure

### Step 1: Check Environment & Install
1. If the repository is not yet cloned on the user's machine, clone it first:
   ```bash
   git clone https://github.com/CharonZheng/research-radar.git
   cd research-radar
   ```
2. Verify Python 3.9+ (`python3 --version`) and confirm the repository directory.
3. Install locally (`pip install -e .` or `uv pip install -e .`). If offline and `PyYAML` is already installed, commands can be run directly via `python3 -m research_radar ...`.

### Step 2: Interview the User (Ask Concisely in 1–2 Rounds)
Collect these 6 pieces of information (offer smart defaults so the user can just confirm):
1. **Research Domains & Keywords**: What fields/topics do they care about? Any exclude keywords?
2. **Sources**: Which ArXiv categories (e.g., `cs.AI`, `cs.LG`, `cs.CL`, `q-bio.NC`, `stat.ML`), RSS feeds (OpenAI, Hugging Face, Nature, Substack, blogs), or web pages?
3. **LLM Provider**: Which LLM do they have access to?
   - `deepseek` / `qwen` / `openai` / `claude` / `gemini` / `ollama` (local, free, no API key) / `openrouter` / `custom` / `none` (rule-based fallback).
   - Ask for `base_url` (only if custom), `model` (confirm preset), and have them provide the API key (or tell them which line in `.env` to paste it into).
4. **Notification Channels**: Where should digests be delivered?
   - Feishu Webhook (`feishu_webhook`, recommended) / Feishu `lark-cli` (`feishu_lark_cli`) / WeCom (`wecom`) / WeChat personal (`wechat_serverchan` or `wechat_pushplus`) / Telegram (`telegram`) / Email (`email`) / Generic Webhook (`webhook`) / none (Obsidian/local only).
5. **Obsidian Knowledge Base (Optional)**: Do they want LLM Wiki sync to a local Obsidian vault? If yes, ask for the vault path and mode (`full_wiki` recommended / `topic_wiki` / `daily_only`).
6. **Schedule**: Combined daily run (e.g., `09:00`) or split (fetch every N hours / at `08:30`, send at `09:00`), timezone (default `Asia/Shanghai`), and OS scheduler (`launchd` on macOS, `cron` on Linux, Task Scheduler on Windows, or built-in `daemon`).

### Step 3: Write `config.yaml` and `.env`
1. Write `config.yaml` based on `config.example.yaml` and the user's answers.
2. Write `.env` with the collected secrets (or leave blank placeholders for the user to paste securely), and run `chmod 600 .env` on macOS/Linux.

### Step 4: Verify Before Going Live
Run in order:
1. `research-radar test` — checks schema, `.env` permissions, LLM config, Obsidian vault writability, and notifier payload rendering (no external messages sent).
2. `research-radar test --live-llm` — optional 10-token ping to confirm API key & base URL work (skip if `llm.enabled: false`).
3. `research-radar run --dry-run` — fetches real sources (or use `--from-cache`), generates digest preview, simulates Obsidian Wiki writes and notifier payloads without mutating the vault or sending messages.
4. Only after the user reviews the preview and confirms, run `research-radar run` (live) or `research-radar test --live-notify`.

### Step 5: Enable Scheduling
1. Preview the platform schedule: `research-radar schedule show`
2. Ask the user to confirm before installing:
   - macOS / Linux: `research-radar schedule install`
   - Windows: run the generated PowerShell script shown by `research-radar schedule install --backend windows`
   - Container / background terminal: `research-radar daemon`
