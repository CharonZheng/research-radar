# Research Radar — 系统设计方案

> 一款可跨平台安装、可自定义研究领域/信息源/调度/LLM/推送渠道/Obsidian Wiki 沉淀的开源科研监控工具与 Agent Skill。

---

## 1. 设计目标与约束

1. **平滑兼容旧版配置**：支持通过 `research-radar migrate --source-dir <legacy_dir>` 从旧版 `fetch_ai_news.py` 与 `build_post.py` 一键迁移，不修改原脚本。
2. **零重依赖、跨平台**：核心包 `research_radar` 仅依赖 Python 3.9+ 标准库与 `PyYAML`（`.env` 解析、HTTP、SMTP、RSS/Atom 解析、HTML 提取、SQLite/JSON 状态存储均使用标准库，HTTP 保留 `curl` 主通道 + `urllib` 兜底以规避 macOS LibreSSL TLS 抖动）。
3. **配置与密钥严格分离**：所有业务逻辑和结构化配置写入 `config.yaml`，所有 API Key / Webhook / Token / 密码仅存于 `.env` 或系统环境变量，绝不进入仓库。
4. **插件化与 Agent 友好**：信息源、通知渠道、LLM 协议、调度后端全部抽象为清晰接口；提供 `init` 交互式向导、`test` 自检、`SKILL.md` 与 `AGENT_SETUP.md`，让另一台设备上的 AI Agent 可通过对话一步步完成部署。

---

## 2. 总体架构

```
                   ┌──────────────────────────────────────────┐
                   │         CLI (`research-radar`)           │
                   │  init | test | fetch | run | send        │
                   │  daemon | schedule | migrate             │
                   └────────────────────┬─────────────────────┘
                                        │
        ┌───────────────────────────────┼───────────────────────────────┐
        ▼                               ▼                               ▼
┌───────────────┐              ┌────────────────┐              ┌────────────────┐
│ Config & Env  │              │   Pipeline     │              │   Scheduler    │
│ config.yaml   │─────────────▶│  Orchestrator  │◀─────────────│ daemon (built) │
│ .env (0600)   │              └───────┬────────┘              │ launchd / cron │
└───────────────┘                      │                       │ win tasksched  │
                                       │                       └────────────────┘
       ┌───────────────────┬───────────┴──────────┬────────────────────┐
       ▼                   ▼                      ▼                    ▼
┌─────────────┐     ┌─────────────┐        ┌─────────────┐     ┌──────────────┐
│  Sources    │     │   Filter    │        │     LLM     │     │   Outputs    │
│  (Plugins)  │────▶│  & Dedup    │───────▶│  Summarizer │────▶│ 1. Markdown  │
│ - arxiv     │     │ topics/kw   │        │ OpenAI-comp │     │ 2. Obsidian  │
│ - rss       │     │ canonical_id│        │ Anthropic   │     │    LLM Wiki  │
│ - web       │     │ state.json  │        │ Fallback    │     │ 3. Notifiers │
└─────────────┘     └─────────────┘        └─────────────┘     │  - feishu    │
                                                               │  - wecom     │
                                                               │  - wechat    │
                                                               │  - email     │
                                                               │  - telegram  │
                                                               │  - webhook   │
                                                               └──────────────┘
```

### 数据流（支持「抓取」与「发送」解耦）
1. **Fetch**：并发抓取 `sources` 中启用的信息源（arXiv 保留 4 级容错链：RSS → 跨类 RSS 拆分 → Atom API → HTML `/list/<cat>/new`），统一归一化为 `NewsItem`（含 `canonical_id`）。
2. **Filter & Dedup**：
   - 基于本地状态文件（`data/state.json`）去重，避免多日重复推送同一条目。
   - 按 `topics` 中定义的 `keywords`（include/exclude）进行归类与打分，保留高相关条目并控制送入 LLM 的上下文体积。
3. **Summarize**：
   - 调用用户配置的 LLM（OpenAI 兼容接口或 Anthropic 原生接口）生成结构化 `Digest`（今日要点、分类精读、概念双链、一句话总结）和统一 Markdown 简报。
   - 当 `llm.enabled: false` 或离线测试时，自动退化为规则摘要模式（不依赖网络）。
4. **Persist & Wiki**：
   - 保存 Markdown 简报到 `data/digests/digest_YYYY-MM-DD.md`（以及最新副本）。
   - 若启用 `obsidian.enabled`，以 **LLM Wiki** 风格增量写入本地 Vault：
     - `<root>/Index.md`（总览 MOC）
     - `<root>/Daily/YYYY-MM-DD.md`（日报，双链指向各条目与主题）
     - `<root>/Topics/<Topic>.md`（主题枢纽页，使用 `<!-- radar:start -->` / `<!-- radar:end -->` 保护用户手写笔记）
     - `<root>/Items/<slug>.md`（单篇文献/资讯笔记，含完整 YAML frontmatter、`canonical_id` 去重与概念双链）
5. **Notify**：
   - 遍历 `notifiers` 中所有启用的渠道并发/顺序推送；支持 `--dry-run` 仅渲染与校验载荷，不触发外部发送。
   - 飞书渠道默认复用 `build_post.py` 的原生 `post` 富文本转换器（含 `cs.​AI` 零宽空格防自动链接修复）。

---

## 3. 配置文件格式

### 3.1 `config.yaml`（非敏感结构化配置）

```yaml
app:
  name: "AI 热点日报"
  language: "zh-CN"          # zh-CN | en
  timezone: "Asia/Shanghai"
  data_dir: "./data"
  window_days: 7             # 保留最近 N 天条目
  recent_hours: 48           # 优先挑选最近 N 小时条目
  dedup_days: 30             # 去重记忆窗口

topics:
  - id: "agents"
    name: "AI Agents & 推理"
    keywords: ["agent", "reasoning", "tool use", "planning", "RL"]
    exclude_keywords: ["survey only"]
    max_items: 6
    tags: ["ai/agents"]
    wiki_folder: "Topics"

sources:
  - id: "arxiv-ai"
    type: "arxiv"            # arxiv | rss | web
    name: "ArXiv cs.AI"
    enabled: true
    categories: ["cs.AI", "cs.LG", "cs.CL"]
    query: ""                # 可选：额外关键词检索
    max_items_per_cat: 12
    prefer_new: true
  - id: "openai-blog"
    type: "rss"
    name: "OpenAI Blog"
    enabled: true
    url: "https://openai.com/news/rss.xml"
    max_items: 10
  - id: "custom-site"
    type: "web"
    name: "Custom Research Site"
    enabled: false
    url: "https://example.org/news"
    link_pattern: "/posts/"
    max_items: 10

llm:
  enabled: true
  provider: "deepseek"       # openai | deepseek | qwen | claude | gemini | ollama | openrouter | custom
  protocol: "openai"         # openai | anthropic
  base_url: "https://api.deepseek.com/v1"
  model: "deepseek-chat"
  api_key_env: "LLM_API_KEY" # 从环境变量 / .env 读取
  temperature: 0.3
  max_tokens: 2500
  timeout: 120
  highlights_count: 3
  custom_prompt: ""          # 可选：追加个性化总结要求

schedule:
  mode: "combined"           # combined（一次抓取并推送） | split（抓取与发送分离）
  fetch:
    times: ["08:30"]         # 每日定时列表 (HH:MM)，与 interval_minutes 二选一或并用
    interval_minutes: null   # 例如 360 表示每 6 小时抓取一次
  send:
    times: ["09:00"]         # 每日发送时间 (HH:MM)
  backend: "auto"            # auto | launchd | cron | windows | daemon

obsidian:
  enabled: false
  vault_path: "${OBSIDIAN_VAULT_PATH}"
  root_folder: "Research Radar"
  write_mode: "full_wiki"    # full_wiki | topic_wiki | daily_only
  dedup_by: "canonical_id"   # canonical_id | url
  update_index: true
  default_tags: ["research-radar"]

notifiers:
  - id: "feishu-bot"
    type: "feishu_webhook"   # feishu_webhook | feishu_lark_cli | wecom | wechat_serverchan | wechat_pushplus | email | telegram | webhook
    enabled: false
    webhook_url_env: "FEISHU_WEBHOOK_URL"
    secret_env: "FEISHU_WEBHOOK_SECRET"
    format: "post"           # post（原生富文本，推荐） | text
  - id: "feishu-legacy"
    type: "feishu_lark_cli"
    enabled: false
    chat_id_env: "FEISHU_CHAT_ID"
    cli_path: "lark-cli"
```

### 3.2 `.env`（敏感凭据，权限 `0600`，已在 `.gitignore` 中排除）

仅保存密钥和个人路径占位符，例如 `LLM_API_KEY`、`FEISHU_WEBHOOK_URL`、`FEISHU_WEBHOOK_SECRET`、`WECOM_WEBHOOK_URL`、`SERVERCHAN_SENDKEY`、`PUSHPLUS_TOKEN`、`TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`、`SMTP_PASSWORD`、`OBSIDIAN_VAULT_PATH` 等。

---

## 4. 目录结构

```
research-radar/
├── pyproject.toml               # Python 打包配置（暴露 `research-radar` CLI）
├── LICENSE                      # MIT 许可证
├── config.example.yaml          # 完整带注释示例配置（入库）
├── .env.example                 # 密钥环境变量模板（入库）
├── config.yaml                  # 本机运行配置（已 gitignore）
├── .gitignore                   # 忽略 .env、config.yaml、运行产物、data/
├── README.md                    # 人类安装与使用指南
├── SKILL.md                     # Agent Skill 标准定义（供 AI Agent 直接加载）
├── AGENT_SETUP.md               # 跨设备 AI Agent 交互式引导配置手册
├── docs/
│   └── DESIGN.md                # 本设计文档
├── research_radar/
│   ├── __init__.py
│   ├── __main__.py              # 支持 `python3 -m research_radar`
│   ├── cli.py                   # CLI 入口（init/test/fetch/run/send/daemon/schedule/migrate）
│   ├── config.py                # config.yaml + .env 加载、校验、模板生成
│   ├── models.py                # NewsItem / Digest / DigestItem 等核心数据结构
│   ├── http_client.py           # curl 主通道 + urllib 兜底 HTTP 工具
│   ├── state.py                 # 持久化去重状态与抓取缓存
│   ├── filter.py                # 主题关键词匹配、排除词过滤与排序
│   ├── pipeline.py              # 端到端抓取/过滤/总结/Obsidian/推送编排
│   ├── sources/
│   │   ├── __init__.py          # 插件注册表
│   │   ├── base.py              # SourcePlugin 抽象基类
│   │   ├── arxiv.py             # ArXiv 多级容错抓取器
│   │   ├── rss.py               # 通用 RSS/Atom 抓取器
│   │   └── web.py               # 通用网页链接抓取器
│   ├── llm/
│   │   ├── __init__.py
│   │   ├── presets.py           # DeepSeek/Qwen/OpenAI/Claude/Gemini/Ollama 预设
│   │   ├── client.py            # OpenAI 兼容 + Anthropic 原生 HTTP 客户端
│   │   └── summarizer.py        # 结构化总结 + 规则回退总结 + Markdown 渲染
│   ├── obsidian/
│   │   ├── __init__.py
│   │   └── writer.py            # LLM Wiki 风格写入（Index/Daily/Topics/Items + 去重）
│   ├── notifiers/
│   │   ├── __init__.py          # 推送渠道插件注册表
│   │   ├── base.py              # NotifierPlugin 抽象基类
│   │   ├── feishu.py            # 飞书 Webhook（含加签）+ lark-cli 兼容渠道
│   │   ├── wecom.py             # 企业微信群机器人
│   │   ├── wechat.py            # 微信（Server酱 / PushPlus）
│   │   ├── email_notifier.py    # SMTP 邮件推送
│   │   ├── telegram.py          # Telegram Bot API 推送
│   │   └── webhook.py           # 通用 HTTP JSON Webhook 扩展接口
│   └── scheduler/
│       ├── __init__.py
│       ├── daemon.py            # 内置跨平台守护调度器
│       └── generators.py        # macOS launchd / Linux cron / Windows 任务计划生成与管理
└── tests/
    ├── test_config.py
    ├── test_sources.py
    ├── test_filter_state.py
    ├── test_llm_summarizer.py
    ├── test_obsidian.py
    ├── test_notifiers.py
    ├── test_scheduler.py
    └── test_cli_pipeline.py
```

---

## 5. 从现有脚本迁移策略

1. **平滑迁移**：
   - 使用 `research-radar migrate --source-dir <legacy_dir>` 可在不修改旧脚本的前提下生成兼容的 `config.yaml`。
2. **何时切换为主运行器**：
   - 用户在 `.env` 中填入 LLM API Key 与推送凭据后，运行 `research-radar test` 确认全部通过，再启用 `research-radar schedule install`（或 `daemon`）即可接管。
