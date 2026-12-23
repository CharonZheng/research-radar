# AGENT_SETUP.md — AI Agent 跨设备对话式安装与配置指南

本文档面向另一台设备上的 **AI Agent**（如 Claude Code、Antigravity、Codex、Hermes、OpenClaw 等）。当你帮用户在他们的电脑上部署 **Research Radar** 时，请严格按照本指南通过对话一步步采集信息、生成配置、完成自检与定时任务安装。

---

## 一、环境检查与安装

如果用户机器上还没有本仓库代码，先克隆并进入项目目录：

```bash
git clone https://github.com/CharonZheng/research-radar.git
cd research-radar
```

然后检查 Python 环境：

```bash
python3 --version   # 需要 >= 3.9
```

安装方式（任选其一）：

```bash
# 推荐：可编辑安装（会注册 `research-radar` 命令）
pip install -e .

# 或使用 uv：
uv pip install -e .

# 若仅装了 PyYAML 不想安装脚手架，后续把所有 `research-radar` 替换为：
python3 -m research_radar
```

> **安全铁律**：所有 API Key、Webhook URL、Bot Token、邮箱密码**只能写入 `.env`**（并在 macOS/Linux 上 `chmod 600 .env`），**严禁明文写入 `config.yaml` 或提交到 Git**。

---

## 二、需要向用户询问的问题清单

不要一次性丢给用户 20 个技术参数，建议分 **2 轮对话** 问清楚（提供默认值方便用户直接回复“默认”）：

### 第 1 轮：内容与输出目标
1. **研究领域与关键词**：你平时重点关注哪些方向？（例如：AI Agent、推理模型、具身智能、生物信息、量化金融……）有没有不想看到的排除词？
2. **信息源偏好**：
   - 要监控哪些 **ArXiv 分类**？（常见：`cs.AI`、`cs.LG`、`cs.CL`、`cs.CV`、`cs.RO`、`stat.ML`、`q-bio.NC`、`q-fin.CP`、`physics.comp-ph`；也可以指定 ArXiv 关键词检索 `query`）
   - 要加哪些 **RSS/博客**？（如 OpenAI Blog、Hugging Face Blog、Google DeepMind、Nature、Substack 等）
   - 有没有无 RSS 的 **普通网页** 需要盯更新？
3. **推送到哪里**：飞书群机器人 / 企业微信机器人 / 微信个人（Server酱或 PushPlus）/ Telegram / 邮件 / 仅本地不推送？（可多选）
4. **是否写入 Obsidian**：需要把每日内容自动以 LLM Wiki 风格（按主题建页、双链、frontmatter、自动去重）写入本地 Obsidian Vault 吗？若需要，请提供 Vault 的本地绝对路径。

### 第 2 轮：模型与定时节奏
5. **大模型 API**：打算用哪个 LLM 做筛选和中文/英文总结？
   - DeepSeek / 通义千问 Qwen / OpenAI / Anthropic Claude / Google Gemini / 本地 Ollama（免费免 Key）/ OpenRouter / 自定义 OpenAI 兼容端点 / 不用 LLM（纯规则汇总）。
   - 若用户不愿把密钥发在聊天记录里，告诉用户先留空，随后引导其手动粘贴到 `.env` 对应行。
6. **定时节奏与时区**：
   - 每天几点推送？（默认 `09:00`，时区默认 `Asia/Shanghai`）
   - 需要「定时/按间隔抓取 + 固定时间统一发送」的分离模式（`split`），还是到点直接抓完就发（`combined`，默认）？

---

## 三、每项配置怎么写

### 3.1 `config.yaml` 核心字段速查

基于 [config.example.yaml](config.example.yaml) 生成 `config.yaml`：

#### 1) 研究领域与主题（`topics`）
- 留空 `topics: []`：不过滤，按信息源分组输出所有最新条目。
- 填写 `topics`：命中 `keywords` 的条目会获得打分并归类到对应主题（也会生成对应的 Obsidian `Topics/<name>.md`）；命中 `exclude_keywords` 的会被剔除。

```yaml
topics:
  - id: "agents"
    name: "AI Agents & Reasoning"
    keywords: ["agent", "reasoning", "tool use", "RL"]
    exclude_keywords: ["survey"]
    max_items: 6
    tags: ["ai/agents"]
    wiki_folder: "Topics"
```

#### 2) 信息源（`sources`）
- **`type: arxiv`**：支持 `categories: ["cs.AI", ...]` 和可选 `query: 'all:"protein folding"'`。自带 4 级容错（RSS → 跨类 RSS 拆分解决周末停更 → Atom API → HTML 列表页）。
- **`type: rss`**：支持任意 RSS 2.0 和 Atom 1.0，只需填 `url` 和 `max_items`。
- **`type: web`**：
  - HTML 网页：填 `url`、`link_pattern`（正则过滤文章链接，如 `"/blog/"`）、可选 `exclude_pattern` 和 `min_title_len`。
  - JSON API：设置 `response_format: "json"`，指定 `items_path`、`title_field`、`link_field`、`summary_field`、`published_field`。

#### 3) 大模型（`llm`）预设速查表

| `provider` | `protocol` | 默认 `base_url` | 推荐 `model` | 是否需要 `LLM_API_KEY` |
|---|---|---|---|---|
| `deepseek` | `openai` | `https://api.deepseek.com/v1` | `deepseek-chat` | 是 |
| `qwen` | `openai` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | 是 |
| `openai` | `openai` | `https://api.openai.com/v1` | `gpt-4o-mini` | 是 |
| `claude` | `anthropic` | `https://api.anthropic.com/v1` | `claude-sonnet-4-20250514` | 是 |
| `gemini` | `openai` | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-2.5-flash` | 是 |
| `ollama` | `openai` | `http://localhost:11434/v1` | `qwen2.5:7b` | **否**（本地运行） |
| `openrouter` | `openai` | `https://openrouter.ai/api/v1` | `deepseek/deepseek-chat` | 是 |
| `custom` | `openai` | `http://localhost:8000/v1`（用户自定义端点） | `your-model-name`（用户自定义模型） | 视服务端而定 |

> 不想配置 LLM 时，直接设 `llm.enabled: false`，程序会自动使用规则摘要模式。

#### 4) Obsidian LLM Wiki（`obsidian`）
```yaml
obsidian:
  enabled: true
  vault_path: "${OBSIDIAN_VAULT_PATH}"  # 真实路径写在 .env
  root_folder: "Research Radar"         # 所有自动生成笔记集中在此子目录，绝不污染其他目录
  write_mode: "full_wiki"               # full_wiki | topic_wiki | daily_only
  dedup_by: "canonical_id"              # canonical_id | url
  update_index: true
  default_tags: ["research-radar"]
```
- `full_wiki` 会自动维护：`Index.md`、`Daily/YYYY-MM-DD.md`、`Topics/<Topic>.md`、`Items/<date> - <title> (<id>).md`。
- Topic 页中 `<!-- radar:items:start --> ... <!-- radar:items:end -->` 之外、以及 `Index.md` 中 `<!-- radar:index:start --> ... <!-- radar:index:end -->` 之外的用户手写内容会被**永久保留**。

#### 5) 推送渠道（`notifiers`）与凭据获取指引

| 渠道 `type` | 所需 `.env` 变量 | 用户如何快速获取 |
|---|---|---|
| `feishu_webhook` | `FEISHU_WEBHOOK_URL`（可选 `FEISHU_WEBHOOK_SECRET`） | 飞书群 → 设置 → 群机器人 → 添加自定义机器人 → 复制 Webhook 地址（如开启签名校验，复制密钥） |
| `feishu_lark_cli` | `FEISHU_CHAT_ID` | 已登录 `lark-cli` 的老用户，填入群/单聊 `oc_...` ID |
| `wecom` | `WECOM_WEBHOOK_URL` | 企业微信群 → 群机器人 → 添加机器人 → 复制 Webhook 地址 |
| `wechat_serverchan` | `SERVERCHAN_SENDKEY` | 登录 `sct.ftqq.com` 微信扫码绑定 → 复制 SendKey（支持 Turbo `SCT...` 和 SC3 `sctp...`） |
| `wechat_pushplus` | `PUSHPLUS_TOKEN` | 登录 `pushplus.plus` 微信扫码 → 一对一推送 → 复制 Token |
| `telegram` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | `@BotFather` `/newbot` 获取 Token；向机器人发消息后访问 `getUpdates` 获取 `chat.id` |
| `email` | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `EMAIL_TO` | QQ/163/Gmail 开启 SMTP 并生成应用专用授权码（非登录密码） |
| `webhook` | `CUSTOM_WEBHOOK_URL`（可选 `CUSTOM_WEBHOOK_TOKEN`） | 任意接收 JSON POST 的服务（Discord/Slack 中转、n8n、Zapier 等） |

#### 6) 调度（`schedule`）
- **合并模式**（每天 09:00 抓完即发）：
  ```yaml
  schedule:
    mode: "combined"
    fetch:
      times: []
      interval_minutes: null
    send:
      times: ["09:00"]
    backend: "auto"
  ```
- **分离模式**（每 6 小时抓一次缓存，每天 09:00 和 20:00 汇总推送）：
  ```yaml
  schedule:
    mode: "split"
    fetch:
      times: ["08:30"]
      interval_minutes: 360
    send:
      times: ["09:00", "20:00"]
    backend: "auto"
  ```

---

## 四、验证步骤（必须按顺序执行）

1. **静态与离线自检（零外部请求、不发真实消息）**：
   ```bash
   research-radar test
   ```
   确认 `[PASS]` 覆盖 Config、`.env` 权限、LLM 配置、Obsidian 路径、已启用推送渠道的载荷渲染。

2. **LLM 连通性测试（仅当 `llm.enabled: true`）**：
   ```bash
   research-radar test --live-llm
   ```
   看到 `Live LLM ping succeeded` 即成功。

3. **端到端试跑（dry-run，不写 Vault、不发群消息）**：
   ```bash
   research-radar run --dry-run
   ```
   把预览出来的 Markdown 摘要、Obsidian 计划创建/更新文件数展示给用户确认。

4. **用户确认后正式运行一次**：
   ```bash
   research-radar run
   ```

5. **预览并安装定时任务**：
   ```bash
   research-radar schedule show
   # 用户确认后：
   research-radar schedule install
   ```
   - macOS 会安装到 `~/Library/LaunchAgents/com.research-radar.*.plist`。
   - Linux 会写入当前用户 `crontab`（带 `# >>> research-radar >>>` 标记，随时可用 `schedule uninstall` 干净卸载）。
   - Windows 会生成 `data/install_windows_schedule.ps1`，提示用户在 PowerShell 中执行。
   - 若用户希望前台或 Docker 常驻运行，使用 `research-radar daemon`。

---

## 五、常见错误与排查

| 现象 / 报错 | 原因 | 解决方法 |
|---|---|---|
| `Config file not found` | 当前目录无 `config.yaml` | 运行 `research-radar init` 或传 `--config /path/to/config.yaml` |
| `Missing LLM API key: please set LLM_API_KEY` | `.env` 未填或变量名不匹配 | 检查 `.env` 中 `LLM_API_KEY=...` 与 `config.yaml` 的 `llm.api_key_env` 是否一致；本地 Ollama 需将 `provider: "ollama"` |
| `LLM API error (401)` | API Key 无效或额度耗尽 | 核对 Key、余额，确认 `base_url` 与该 Key 所属平台一致（如 Qwen 需用 DashScope 兼容端点） |
| `LLM API error (404)` | `base_url` 或 `model` 名称写错 | 检查模型名拼写；OpenAI 兼容端点一般以 `/v1` 结尾（勿重复拼 `/chat/completions`） |
| `curl exit ...` / TLS 握手失败 | 网络代理或 macOS LibreSSL 抖动 | 工具已内置 `curl` 主通道 + `urllib` 兜底；若在需代理网络环境，在 `.env` 或 shell 中设置 `HTTPS_PROXY` |
| ArXiv 周末抓取为空 | ArXiv 周六日不更新 RSS | 内置 4 级兜底（跨类 RSS 拆分 → Atom API → HTML 列表页），若仍为空可调大 `app.window_days` |
| 飞书推送返回 `19021` (sign match fail) | 开了签名校验但密钥不对或本机时钟偏差大 | 核对 `.env` 中的 `FEISHU_WEBHOOK_SECRET` 并校准系统时间 |
| 飞书把列表渲染成乱码表格 | 使用了普通 Markdown 卡片而非原生 `post` | 确保 `feishu_webhook` 配置 `format: "post"`（默认已开启） |
| `Obsidian vault path does not exist` | `.env` 未填 `OBSIDIAN_VAULT_PATH` 或路径有空格未加引号 | 检查 `.env` 中 `OBSIDIAN_VAULT_PATH="/Users/.../My Vault"`（含空格请用双引号包裹） |
| `launchctl load failed` (macOS) | 日志目录权限或 plist 已加载 | 先运行 `research-radar schedule uninstall` 再重新 `install`；确保 `data/logs` 可写 |
| 微信个人推送收不到 | Server酱免费版额度或 PushPlus 未绑定微信 | 前往对应后台测试通道并确认已关注其服务号 |
