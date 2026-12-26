# Research Radar（科研与 AI 热点自动监控）

本地可视化配置台与配置后端接口契约见 [CONFIG_API.md](docs/CONFIG_API.md)。

一款轻量、跨平台、插件化的自动资讯抓取、大模型精读总结、Obsidian 知识库沉淀（LLM Wiki 风格）与多渠道定时推送工具。

- **自定义研究领域与信息源**：支持 ArXiv 任意分类/关键词检索、RSS/Atom 订阅、HTML 网页与 JSON 接口监控，配合主题关键词、排除词和去重窗口。
- **接入任意大模型 API**：内置 DeepSeek / 通义千问 Qwen / OpenAI / Anthropic Claude / Google Gemini / 本地 Ollama / OpenRouter / 自定义端点预设，也支持 `llm.enabled: false` 纯规则摘要。
- **可选 Obsidian LLM Wiki 写入**：自动维护 `Index.md`、`Daily/`、`Topics/`、`Items/`，带 YAML frontmatter 与双链 `[[...]]`，永久保留你的手写笔记。
- **插件化多渠道推送**：飞书群机器人（原生 `post` 富文本 + 可选加签）、飞书 `lark-cli`、企业微信群机器人、微信个人推送（Server酱 / PushPlus）、Telegram Bot、SMTP 邮件、通用 HTTP Webhook。
- **灵活定时调度**：支持合并模式与分离模式，一键生成/安装 **macOS `launchd` / Linux `cron` / Windows 任务计划**，或运行内置跨平台守护进程 `daemon`。
- **密钥严格隔离**：所有 API Key / Webhook / Token / 密码与个人路径均仅存放于本地 `.env`（`0600` 权限），绝不写入 `config.yaml` 或 Git。

---

## 目录

- [一、获取与安装](#一获取与安装)
- [二、两种配置方式](#二两种配置方式)
- [三、分模块完整配置说明](#三分模块完整配置说明)
  - [3.1 配置文件职责与密钥隔离原则](#31-配置文件职责与密钥隔离原则)
  - [3.2 研究领域与主题（topics）及信息源（sources）](#32-研究领域与主题topics及信息源sources)
  - [3.3 接入自己的 LLM API（llm）](#33-接入自己的-llm-apillm)
  - [3.4 Obsidian LLM Wiki 写入（obsidian）](#34-obsidian-llm-wiki-写入obsidian)
  - [3.5 推送渠道配置与凭据获取指引（notifiers）](#35-推送渠道配置与凭据获取指引notifiers)
  - [3.6 定时抓取与发送节奏（schedule 与 daemon）](#36-定时抓取与发送节奏schedule-与-daemon)
- [四、自检与试跑顺序](#四自检与试跑顺序)
- [五、常用 CLI 命令速览](#五常用-cli-命令速览)
- [六、从旧版脚本迁移](#六从旧版脚本迁移)
- [七、文档索引与开发测试](#七文档索引与开发测试)

---

## 一、获取与安装

环境要求：**Python 3.9+**（核心仅依赖 `PyYAML`，其余解析、HTTP、SMTP、调度均使用标准库）。

### 1. 克隆仓库

```bash
git clone https://github.com/CharonZheng/research-radar.git
cd research-radar
```

### 2. 安装方式（三选一）

```bash
# 方式 A：使用 pip 本地可编辑安装（推荐，会注册 `research-radar` 命令）
pip install -e .

# 方式 B：使用 uv 安装
uv pip install -e .

# 方式 C：免安装直接运行（只需当前环境已安装 PyYAML：`pip install pyyaml`）
python3 -m research_radar --help
```

> 若采用免安装方式，下文所有 `research-radar ...` 命令均可直接替换为 `python3 -m research_radar ...`。

---

## 二、三种配置方式

### 方式一（首次部署最直观）：本地可视化配置台（Web UI）

安装包内置零外部资源的响应式中文配置界面，仅监听本机回环地址 `127.0.0.1`，可直接完成模型（OpenAI / Claude / DeepSeek / GLM / MiniMax / 本地模型 / 自定义及其他兼容预设）、研究主题关键词、HTTPS RSS 源、Obsidian Vault 根目录与可选库内子目录（带实际写入位置预览）、飞书内部应用与会话 ID、推送时间与时区设置：

```bash
# 1. 如果尚未创建 config.yaml，可先复制模板
cp config.example.yaml config.yaml

# 2. 启动本地配置台（自动同时提供网页 UI 与 /api/config 接口）
research-radar config-api --config ./config.yaml --env ./.env --port 8765
```

然后在浏览器打开：`http://127.0.0.1:8765/`

安全与生效说明：
- **密钥只写不读**：所有 API Key 与飞书凭据仅写入本机 `.env`（POSIX 权限 `0600`），网页不会回显已有密钥，保存后自动清空输入框；留空项会保留 `.env` 中的原有值。
- **零外部副作用与零外部资源**：保存不会抓取源、调用模型、发送测试消息、写入 Obsidian 或修改系统定时任务；界面不加载任何外部 CDN 字体/脚本/图片。
- **`daemon` 自动生效**：运行中的 `research-radar daemon --config ...` 会在下一次轮询时自动检测并重载最新 `config.yaml` 与 `.env`（包括新的推送时间与时区）。
- **静态系统定时任务需重装**：通过 `schedule install` 创建的 macOS `launchd` / Linux `cron` / Windows 任务计划不会自动更新，修改推送时间或时区后需手动重新执行 `research-radar schedule install`。
- **保存后建议自检**：按 [四、自检与试跑顺序](#四自检与试跑顺序) 先执行 `research-radar test` 与 `research-radar run --dry-run`。

### 方式二（推荐）：AI Agent 对话式配置

如果你正在使用 **Claude Code、Antigravity、Codex、Cursor、Hermes** 等 AI Agent，无需手写 YAML，直接把下面这段指令复制给你的 Agent，它会通过 1–2 轮简短对话帮你完成全部配置、自检与定时任务安装：

```text
请阅读本仓库根目录下的 AGENT_SETUP.md，按里面的步骤通过对话帮我完成 Research Radar 的安装、config.yaml 与 .env 配置、安全自检（先 dry-run 预览，不要未经我确认发送真实通知）以及定时任务设置。
```

**加载 Agent Skill（`SKILL.md`）**：
- 本仓库根目录内置了标准 Skill 文件 [SKILL.md](SKILL.md)。
- 在支持 Skills 的客户端（如 Claude Code、Antigravity、Codex、Hermes 等）中，可直接将该仓库目录或 `SKILL.md` 注册为 Skill（或让 Agent 先读取 `SKILL.md` 与 `AGENT_SETUP.md`），之后只需说“帮我配置/修改 Research Radar”即可触发标准引导流程。

### 方式三：手动配置

#### A. 使用交互式初始化向导（最快）

```bash
research-radar init
```

向导会依次询问：日报名称、语言与时区、研究主题与关键词、信息源、LLM 供应商与密钥、Obsidian Vault 路径、推送渠道和定时时间，并自动生成 `config.yaml` 和 `.env`（密钥仅写入 `.env`，并在 macOS/Linux 上自动设为 `0600` 权限）。

#### B. 从模板手动复制并编辑

```bash
cp config.example.yaml config.yaml
cp .env.example .env
chmod 600 .env
```

然后按下方 [三、分模块完整配置说明](#三分模块完整配置说明) 逐项填写 `config.yaml` 和 `.env`。

---

## 三、分模块完整配置说明

### 3.1 配置文件职责与密钥隔离原则

| 文件 | 是否入库 | 存放内容 |
|---|---|---|
| `config.yaml` | **否**（已在 `.gitignore`） | 非敏感结构化配置：日报基础设置、主题、信息源、LLM 模型参数、调度规则、Obsidian 选项、启用的推送渠道 |
| `.env` | **否**（已在 `.gitignore`） | 所有敏感凭据与个人本地路径：API Key、Webhook URL/Secret、Bot Token、邮箱授权码、Obsidian Vault 绝对路径 |

**密钥引用规则**：
1. 推送渠道与 LLM 密钥通过 `*_env` 字段声明环境变量名（例如 `api_key_env: "LLM_API_KEY"`、`webhook_url_env: "FEISHU_WEBHOOK_URL"`），程序运行时自动从 `.env` 或系统环境变量读取。
2. 任意字符串配置项也支持 `${VAR}` 或 `${VAR:-default}` 占位符展开（例如 `vault_path: "${OBSIDIAN_VAULT_PATH}"`）。
3. 请始终在 macOS/Linux 上保持 `.env` 权限为 `chmod 600 .env`，切勿把真实密钥明文写入 `config.yaml` 或提交到 Git。

`app` 基础配置项（位于 `config.yaml` 顶部）：

```yaml
app:
  name: "AI 热点日报"         # 日报标题（用于 Markdown、Obsidian、推送标题）
  language: "zh-CN"          # zh-CN | en
  timezone: "Asia/Shanghai"  # IANA 时区名（用于日报日期与 daemon 调度）
  data_dir: "./data"         # 缓存、去重状态、历史简报与日志目录
  window_days: 7             # 丢弃早于 N 天的旧条目
  recent_hours: 48           # 优先排序最近 N 小时发布的条目
  dedup_days: 30             # 记住已推送条目 N 天，避免重复推送
```

---

### 3.2 研究领域与主题（`topics`）及信息源（`sources`）

#### 1) 研究领域与主题（`topics`）

每个主题支持以下字段：

| 字段 | 说明 |
|---|---|
| `id` | 主题唯一标识（英文短横线，如 `agents`） |
| `name` | 主题显示名称（用于日报分组标题，也会作为 Obsidian `Topics/<name>.md` 文件名） |
| `keywords` | 匹配关键词列表（不区分大小写；命中标题加 3.0 分，命中摘要加 1.5 分） |
| `exclude_keywords` | 排除词列表；标题或摘要命中任意排除词时，不归入该主题 |
| `max_items` | 该主题单次最多保留的条目数（默认 `8`） |
| `tags` | 命中该主题时自动附加的标签列表（会同步写入 Obsidian frontmatter） |
| `wiki_folder` | Obsidian 主题目录声明（默认 `"Topics"`） |

```yaml
topics:
  - id: "agents"
    name: "AI Agents & Reasoning"
    keywords: ["agent", "reasoning", "tool use", "planning", "reinforcement learning"]
    exclude_keywords: ["survey"]
    max_items: 6
    tags: ["ai/agents"]
    wiki_folder: "Topics"

  - id: "llm-systems"
    name: "LLM Architecture & Systems"
    keywords: ["transformer", "inference", "quantization", "vllm", "diffusion", "lora"]
    exclude_keywords: []
    max_items: 6
    tags: ["ai/systems"]
    wiki_folder: "Topics"
```

> **`topics: []` 留空行为**：如果你不想做关键词过滤，只需将 `topics: []` 留空。此时程序会保留所有启用信息源抓取到的全部新条目，按新鲜度（`recent_hours`）与 ArXiv 首发（`new`）排序，并直接按信息源分组输出。

#### 2) 信息源（`sources`）

支持三种插件类型：`arxiv`、`rss`、`web`，可在 `sources` 列表中自由组合（`enabled: false` 可临时关闭）：

```yaml
sources:
  # 1) ArXiv：支持任意分类列表和/或自定义 API 关键词检索 query
  #    内置 4 级容错链：直连 RSS -> 跨类 RSS 拆分（周末兜底）-> Atom API -> HTML 列表页
  - id: "arxiv-core"
    type: "arxiv"
    name: "ArXiv"
    enabled: true
    categories: ["cs.AI", "cs.LG", "cs.CL"]   # 也支持 cs.CV / cs.RO / stat.ML / q-bio.NC / q-fin.CP 等
    query: ""                                  # 可选额外 ArXiv API 检索，如 'all:"protein folding"'
    max_items_per_cat: 12
    prefer_new: true                           # 优先 Announce Type: new 而非 cross-list

  # 2) RSS / Atom：支持任意标准 RSS 2.0 和 Atom 1.0 订阅源
  - id: "openai-blog"
    type: "rss"
    name: "OpenAI Blog"
    enabled: true
    url: "https://openai.com/news/rss.xml"
    max_items: 10
    # category: "AI Labs"                      # 可选：自定义分组名
    # timeout: 45                              # 可选：请求超时（秒）

  # 3) Web（HTML 网页抓取）：无 RSS 时直接提取页面 <a> 链接并用正则筛选
  - id: "anthropic-news"
    type: "web"
    name: "Anthropic News"
    enabled: false
    url: "https://www.anthropic.com/news"
    link_pattern: "/news/"                     # 正则：仅保留 URL 匹配此模式的链接
    exclude_pattern: "/news/tag/"              # 可选正则：排除不想要的链接
    min_title_len: 8                           # 可选：过滤过短的导航锚文本（默认 8）
    max_items: 10

  # 4) Web（JSON API 抓取）：直接解析返回 JSON 列表的接口
  - id: "custom-json-api"
    type: "web"
    name: "Custom JSON Feed"
    enabled: false
    url: "https://example.org/api/posts.json"
    response_format: "json"
    items_path: "data.items"                   # 点分路径指向数组；根节点本身是数组时留空 ""
    title_field: "title"                       # 默认 "title"
    link_field: "url"                          # 默认 "url"
    summary_field: "summary"                   # 默认 "summary"
    published_field: "published_at"            # 默认 "published_at"
    max_items: 10
```

---

### 3.3 接入自己的 LLM API（`llm`）

#### LLM 的作用与无 LLM 回退模式

- 开启 `llm.enabled: true` 时，大模型会从候选条目中为每个分组精选最重要内容，生成**今日要点（Highlights）**、**1–2 句干货摘要与 Takeaway**、**2–4 个 Obsidian 概念双链词**以及**一句话总结**。
- 如果暂时不想配置模型，或希望完全离线/零费用运行，直接设置 `llm.enabled: false`，程序会自动切换为**纯规则摘要模式**（直接截取原文摘要按分组渲染）。即便开启了 LLM，如果某次网络或接口临时失败，也会自动优雅降级为规则摘要，不会导致当天推送中断。

#### 内置 LLM 预设一览

以下预设与 `research_radar/llm/presets.py` 源码严格一致：

| `provider` | `protocol` | 默认 `base_url` | 推荐 `model` | 是否需要 `LLM_API_KEY` |
|---|---|---|---|---|
| `deepseek` | `openai` | `https://api.deepseek.com/v1` | `deepseek-chat` | 是 |
| `qwen` | `openai` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | 是 |
| `openai` | `openai` | `https://api.openai.com/v1` | `gpt-4o-mini` | 是 |
| `claude` | `anthropic` | `https://api.anthropic.com/v1` | `claude-sonnet-4-20250514` | 是 |
| `gemini` | `openai` | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-2.5-flash` | 是 |
| `ollama` | `openai` | `http://localhost:11434/v1` | `qwen2.5:7b` | **否**（本地运行） |
| `openrouter` | `openai` | `https://openrouter.ai/api/v1` | `deepseek/deepseek-chat` | 是 |
| `custom` | `openai` | `http://localhost:8000/v1`（改为你的端点） | `your-model-name`（改为你的模型） | 视服务端而定 |

#### `config.yaml` 与 `.env` 写法

`config.yaml`（以 DeepSeek 为例，其他预设按上表替换 `provider` / `protocol` / `base_url` / `model` 即可）：

```yaml
llm:
  enabled: true
  provider: "deepseek"
  protocol: "openai"                          # openai（绝大多数服务） | anthropic（Claude 原生）
  base_url: "https://api.deepseek.com/v1"     # 写到 /v1 即可，无需手动拼接 /chat/completions
  model: "deepseek-chat"
  api_key_env: "LLM_API_KEY"                  # 从 .env 读取的变量名
  temperature: 0.3
  max_tokens: 2500
  timeout: 120
  highlights_count: 3                         # 今日要点条数
  items_per_section: 4                        # 每个分组精选条数上限
  custom_prompt: ""                           # 可选：追加你的个性化总结要求（如强调方法对比/开源代码）
```

`.env`：

```dotenv
# DeepSeek / Qwen / OpenAI / Claude / Gemini / OpenRouter / Custom 共用此变量名
# 如需改为其他变量名，同步修改 config.yaml 中的 llm.api_key_env 即可
LLM_API_KEY=your-api-key-here
```

> **使用 Anthropic Claude 原生接口**：设 `provider: "claude"`、`protocol: "anthropic"`、`base_url: "https://api.anthropic.com/v1"`、`model: "claude-sonnet-4-20250514"`，密钥仍填在 `.env` 的 `LLM_API_KEY`。  
> **使用本地 Ollama（免费免 Key）**：先启动 `ollama serve` 并 `ollama pull qwen2.5:7b`，在 `config.yaml` 设 `provider: "ollama"`、`base_url: "http://localhost:11434/v1"`、`model: "qwen2.5:7b"`，`.env` 中 `LLM_API_KEY` 留空即可。

---

### 3.4 Obsidian LLM Wiki 写入（`obsidian`）

开启后，每次运行都会自动把精选资讯按 **LLM Wiki** 风格增量写入你的本地 Obsidian Vault。

#### `config.yaml` 与 `.env` 配置

`config.yaml`：

```yaml
obsidian:
  enabled: true
  vault_path: "${OBSIDIAN_VAULT_PATH}"  # 真实本地路径写在 .env，不要写死在 config.yaml
  root_folder: "Research Radar"         # 可选库内子目录（支持中文、空格与多级 /）；设为 "" 直接写入 Vault 根目录，缺省为 "Research Radar"
  write_mode: "full_wiki"               # full_wiki | topic_wiki | daily_only
  dedup_by: "canonical_id"              # canonical_id | url
  update_index: true                    # 是否自动维护 Index.md 总览 MOC
  default_tags: ["research-radar"]      # 附加到所有生成笔记的默认标签
```

`.env`：

```dotenv
# 路径如果包含空格，务必使用双引号包裹！
OBSIDIAN_VAULT_PATH="/Users/you/Documents/My Obsidian Vault"
```

#### 三种 `write_mode` 对比

| `write_mode` | 生成/更新的文件 | 适用场景 |
|---|---|---|
| `full_wiki`（推荐） | `Index.md` + `Daily/YYYY-MM-DD.md` + `Topics/<主题>.md` + `Items/<日期> - <标题> (<id>).md` | 完整知识库沉淀：单篇文献/文章独立建页，含完整 frontmatter、概念双链和个人笔记区 |
| `topic_wiki` | `Index.md` + `Daily/YYYY-MM-DD.md` + `Topics/<主题>.md`（摘要直接内联在主题页） | 轻量知识库：按主题和日期归档，但不为每篇文章建独立文件 |
| `daily_only` | 仅 `Daily/YYYY-MM-DD.md` | 仅留存每日简报归档 |

#### 去重机制

- `dedup_by: "canonical_id"`（默认）：基于规范化 ID 去重（如 ArXiv 论文自动归一化为 `arxiv:2601.00001`，忽略版本号 `v1/v2`）。
- `dedup_by: "url"`：基于文章原始链接去重。
- 每次写入前会扫描 `Items/` 下现有笔记的 YAML frontmatter（结合 `data/state.json` 记录），已存在的条目直接复用原笔记双链并跳过重复创建；主题枢纽页内部也通过 `<!-- id:... -->` 注释标记防重复追加。

#### 目录结构与手写内容永久保留机制

```text
<你的 Vault>/
└── Research Radar/
    ├── Index.md                                  # 总览 MOC（所有主题枢纽 + 最近 30 天日报）
    ├── Daily/
    │   └── 2026-01-01.md                         # 每日简报（双链指向主题页与条目页）
    ├── Topics/
    │   └── AI Agents & Reasoning.md              # 主题枢纽页（按时间倒序累积该领域全部条目）
    └── Items/
        └── 2026-01-01 - Paper Title (2601.00001).md  # 单篇条目笔记（YAML frontmatter + 摘要 + Notes）
```

- **标记外手写内容永久保留**：
  - 在 `Topics/<主题>.md` 中，程序只更新 `<!-- radar:items:start -->` 与 `<!-- radar:items:end -->` 之间的列表；你在标记上方或下方写的任何研究思路、框架梳理都会**永久保留**。
  - 在 `Index.md` 中，程序只更新 `<!-- radar:index:start -->` 与 `<!-- radar:index:end -->` 之间的导航区块；标记外手写内容同样**永久保留**。
  - 在 `Items/*.md` 中，每篇条目页只创建一次（重复遇到会自动跳过），你可以放心在 `## Notes` 下记录精读批注。

---

### 3.5 推送渠道配置与凭据获取指引（`notifiers`）

可同时启用一个或多个渠道；如只需写入 Obsidian / 本地保存 Markdown，可把所有渠道设为 `enabled: false`（或 `notifiers: []`）。

#### 全部 8 种内置渠道总表

| 渠道 `type` | 所需 `.env` 变量 | 凭据获取路径 |
|---|---|---|
| `feishu_webhook` | `FEISHU_WEBHOOK_URL`（可选 `FEISHU_WEBHOOK_SECRET`） | 飞书群 → 设置 → 群机器人 → 添加自定义机器人 → 复制 Webhook 地址；若开启「签名校验」，同时复制密钥 |
| `feishu_lark_cli` | `FEISHU_CHAT_ID` | 已在本机安装并登录 `lark-cli` 的用户，填入目标群/单聊的 `oc_...` ID |
| `wecom` | `WECOM_WEBHOOK_URL` | 企业微信群 → 群机器人 → 添加机器人 → 复制 Webhook 地址（超长消息自动按 4KB 分片） |
| `wechat_serverchan` | `SERVERCHAN_SENDKEY` | 登录 [sct.ftqq.com](https://sct.ftqq.com/) 微信扫码绑定 → 复制 SendKey（自动兼容 Turbo `SCT...` 与 SC3 `sctp...`） |
| `wechat_pushplus` | `PUSHPLUS_TOKEN` | 登录 [pushplus.plus](https://www.pushplus.plus/) 微信扫码 → 一对一推送 → 复制 Token（群组推送可额外填 `topic`） |
| `telegram` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | 在 Telegram 找 `@BotFather` 执行 `/newbot` 获取 Token；给机器人发一条消息后访问 `https://api.telegram.org/bot<TOKEN>/getUpdates` 读取 `chat.id` |
| `email` | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `EMAIL_TO` | 在 QQ 邮箱 / 163 / Gmail 设置中开启 SMTP 并生成**应用专用授权码**（注意：填授权码而非登录密码；`EMAIL_TO` 支持逗号分隔多个收件人） |
| `webhook` | `CUSTOM_WEBHOOK_URL`（可选 `CUSTOM_WEBHOOK_TOKEN`） | 任意接收 HTTP JSON POST 的服务端（n8n / Zapier / Discord·Slack 中转 / 自建服务）；设置 Token 时会以 `Authorization: Bearer <token>` 发送 |

#### 关键渠道 YAML 示例（写入 `config.yaml` 的 `notifiers:` 下）

```yaml
notifiers:
  # 1) 飞书自定义群机器人（推荐：format: "post" 使用原生富文本，避免 Markdown 表格误渲染，并自动防 cs.AI 误链）
  - id: "feishu-bot"
    type: "feishu_webhook"
    enabled: true
    webhook_url_env: "FEISHU_WEBHOOK_URL"
    secret_env: "FEISHU_WEBHOOK_SECRET"   # 未开启飞书签名校验时 .env 中留空即可
    format: "post"                        # post（推荐） | text

  # 2) 飞书 lark-cli（兼容旧版工作流）
  - id: "feishu-lark-cli"
    type: "feishu_lark_cli"
    enabled: false
    chat_id_env: "FEISHU_CHAT_ID"
    cli_path: "lark-cli"

  # 3) 企业微信群机器人（自动按 ~3.8KB/片安全分片发送 Markdown）
  - id: "wecom-bot"
    type: "wecom"
    enabled: false
    webhook_url_env: "WECOM_WEBHOOK_URL"

  # 4) 微信个人推送：Server酱 / PushPlus（二选一或并用）
  - id: "wechat-serverchan"
    type: "wechat_serverchan"
    enabled: false
    sendkey_env: "SERVERCHAN_SENDKEY"

  - id: "wechat-pushplus"
    type: "wechat_pushplus"
    enabled: false
    token_env: "PUSHPLUS_TOKEN"
    topic: ""                             # 可选：PushPlus 群组编码
    template: "markdown"                  # 可选：默认 markdown

  # 5) Telegram Bot（自动按长消息分片，HTML 格式渲染）
  - id: "telegram-bot"
    type: "telegram"
    enabled: false
    bot_token_env: "TELEGRAM_BOT_TOKEN"
    chat_id_env: "TELEGRAM_CHAT_ID"

  # 6) SMTP 邮件（同时附带纯文本与 HTML 正文）
  - id: "email-smtp"
    type: "email"
    enabled: false
    smtp_host_env: "SMTP_HOST"
    smtp_port_env: "SMTP_PORT"            # SSL 默认 465；STARTTLS 一般 587
    smtp_user_env: "SMTP_USER"
    smtp_password_env: "SMTP_PASSWORD"
    from_env: "EMAIL_FROM"
    to_env: "EMAIL_TO"
    use_ssl: true                         # true = SMTP_SSL | false = STARTTLS

  # 7) 通用 JSON Webhook
  - id: "custom-webhook"
    type: "webhook"
    enabled: false
    url_env: "CUSTOM_WEBHOOK_URL"
    token_env: "CUSTOM_WEBHOOK_TOKEN"
```

只需在 `.env` 中填写你**已启用**渠道对应的环境变量即可（详见 [.env.example](.env.example)）。

---

### 3.6 定时抓取与发送节奏（`schedule` 与 `daemon`）

#### 模式对比：`combined`（合并） vs `split`（分离）

**合并模式（`combined`，默认）**：在指定时间点一次完成「抓取 → 过滤 → LLM 总结 → 写 Obsidian → 推送」。

```yaml
schedule:
  mode: "combined"
  fetch:
    times: []                  # combined 模式下忽略 fetch.times
    interval_minutes: null     # 可选：若填数字（如 360），也会每 N 分钟触发一次完整 run
  send:
    times: ["09:00"]           # 每天 09:00 执行完整 run（支持多个时间点，如 ["09:00", "20:00"]）
  backend: "auto"              # auto | launchd | cron | windows | daemon
```

**分离模式（`split`）**：把「抓取缓存」和「汇总发送」拆开，适合高频轮询防漏稿、固定早晚各推送一次。

```yaml
schedule:
  mode: "split"
  fetch:
    times: ["08:30"]           # 每天 08:30 抓取并写入 data/latest_fetch.json
    interval_minutes: 360      # 同时每 6 小时抓取一次（如不需要周期抓取设为 null）
  send:
    times: ["09:00", "20:00"]  # 每天 09:00 和 20:00 基于缓存统一总结、写 Obsidian 并推送
  backend: "auto"
```

#### 系统定时任务管理（`schedule show / install / uninstall`）

```bash
# 1. 预览当前系统将生成的定时配置（不会改动系统）
research-radar schedule show

# 2. 预演安装
research-radar schedule install --dry-run

# 3. 正式安装系统定时任务
research-radar schedule install

# 4. 需要时干净卸载
research-radar schedule uninstall
```

也可通过 `--backend launchd|cron|windows|daemon` 显式指定目标平台：

- **macOS（`launchd`）**：在 `~/Library/LaunchAgents/` 下写入 `com.research-radar.run.plist`（分离模式为 `.fetch.plist` 和 `.send.plist`）并自动 `launchctl load`，日志输出到 `data/logs/`。
- **Linux（`cron`）**：在当前用户 `crontab` 中写入带 `# >>> research-radar >>> ... # <<< research-radar <<<` 标记的独立区块，不影响已有定时任务，卸载时可精准清除。
- **Windows（任务计划）**：在 `data/install_windows_schedule.ps1` 生成 PowerShell 注册脚本，按命令提示在 PowerShell 中执行即可：
  ```powershell
  powershell -ExecutionPolicy Bypass -File "data\install_windows_schedule.ps1"
  ```

#### 内置跨平台常驻调度器（`daemon`）

如果不方便配置系统级定时任务（如 Docker 容器、云服务器后台 `tmux`/`systemd`），可直接启动纯 Python 内置守护调度器：

```bash
research-radar daemon
# 可选参数：--poll-seconds 20（轮询间隔秒数），--dry-run（仅模拟不发消息）
```

---

## 四、自检与试跑顺序

完成 `config.yaml` 和 `.env` 配置后，请严格按以下顺序验证，确保正式推送前万无一失：

```bash
# 第 1 步：离线自检（校验配置格式、.env 权限、Obsidian 路径、推送载荷渲染；不发任何外部消息）
research-radar test

# 第 2 步：实测 LLM 连通性（仅发送约 10 tokens 的极小测试请求；若 llm.enabled: false 可跳过）
research-radar test --live-llm

# 第 3 步：全流程 dry-run 试跑（真实抓取并预览生成的 Markdown 与 Obsidian 计划，不写 Vault、不发群消息）
research-radar run --dry-run

# 第 4 步：确认预览效果满意后，正式运行一次
research-radar run

# 第 5 步：安装定时任务（先预览，再安装）
research-radar schedule show
research-radar schedule install
```

> 如需单独测试已启用推送渠道的真实投递效果，也可运行 `research-radar test --live-notify`（会向已启用渠道发送一条自检样例消息，请确认后再执行）。

---

## 五、常用 CLI 命令速览

所有命令均支持 `--config <path>`（默认 `config.yaml`）和 `--env <path>`（默认同目录 `.env`）：

| 命令 | 说明 |
|---|---|
| `research-radar init [--force] [--non-interactive]` | 交互式初始化 `config.yaml` 和 `.env` |
| `research-radar test [--live-llm] [--live-notify]` | 全面自检（默认安全 dry-run，不发真实通知） |
| `research-radar fetch [--json] [--no-cache] [--include-seen]` | 仅抓取、去重并写入缓存 `data/latest_fetch.json` |
| `research-radar run [--dry-run] [--from-cache] [--skip-llm] [--skip-obsidian] [--skip-notify] [--include-seen] [--date YYYY-MM-DD] [--print-markdown]` | 全流程：抓取 → 过滤去重 → 总结 → Obsidian → 推送 |
| `research-radar send [--dry-run] [--skip-llm] [--skip-obsidian]` | 基于上次抓取缓存（或最新简报）执行总结与推送（分离模式用） |
| `research-radar daemon [--poll-seconds 20] [--dry-run]` | 启动内置跨平台定时调度器 |
| `research-radar schedule show\|install\|uninstall [--backend auto\|launchd\|cron\|windows\|daemon] [--dry-run]` | 预览 / 安装 / 卸载系统定时任务 |
| `research-radar config-api --config <path> [--env <path>] [--port 8765]` | 启动仅监听 `127.0.0.1` 的本地可视化配置台与配置 API |
| `research-radar migrate --source-dir <dir> --output config.yaml` | 从旧版 `fetch_ai_news.py` 一键生成兼容的 `config.yaml` |

---

## 六、从旧版脚本迁移

如果你此前使用过旧版单文件脚本（`fetch_ai_news.py` / `build_post.py`），可通过以下命令在不改动原目录的前提下生成兼容的 `config.yaml`：

```bash
research-radar migrate --source-dir /path/to/legacy-dir --output config.yaml
```

---

## 七、文档索引与开发测试

### 文档索引

- [AGENT_SETUP.md](AGENT_SETUP.md) — AI Agent 跨设备对话式配置指南与**完整常见报错排查表**
- [SKILL.md](SKILL.md) — 标准 Agent Skill 定义文件（供支持 Skills 的 AI Agent 加载）
- [docs/DESIGN.md](docs/DESIGN.md) — 系统总体架构、数据流与目录设计文档
- [config.example.yaml](config.example.yaml) / [.env.example](.env.example) — 完整带注释配置与环境变量模板

### 开发与测试

```bash
python3 -m pytest -v
```

### License

MIT — 详见 [LICENSE](LICENSE)。
