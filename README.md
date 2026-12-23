# Research Radar（科研与 AI 热点自动监控）

一款轻量、跨平台、插件化的自动资讯抓取、大模型精读总结、Obsidian 知识库沉淀（LLM Wiki 风格）与多渠道定时推送工具。

> **AI Agent 一键引导配置**：如果你正在使用 Claude Code、Antigravity、Codex、Hermes 或其他 AI Agent，直接让它读取本仓库的 [AGENT_SETUP.md](AGENT_SETUP.md) 或加载 [SKILL.md](SKILL.md)，即可通过对话一步步为你配好所有参数！

---

## 核心特性

1. **自定义研究领域与主题**：在 `config.yaml` 中自由配置关键词、排除词、信息源（ArXiv 任意分类/关键词检索、RSS/Atom 订阅、通用网页/JSON 监控）。
2. **自定义抓取与发送节奏**：支持合并模式（一次抓取并发送）或分离模式（按间隔/定时抓取缓存、固定时间总结发送）；内置跨平台守护调度器（`daemon`），也可一键生成/安装 **macOS `launchd` / Linux `cron` / Windows 任务计划**。
3. **可选 Obsidian LLM Wiki 写入**：自动生成 `Index.md`（MOC 总览）、`Daily/YYYY-MM-DD.md`（日报）、`Topics/<主题>.md`（主题枢纽页，保留你在标记外的手写笔记）、`Items/<条目>.md`（带完整 YAML frontmatter 与双链 `[[...]]`），基于 `canonical_id` / URL 自动去重。
4. **插件化多渠道推送**：
   - 飞书群机器人 Webhook（原生 `post` 富文本防误渲染表格、支持 HMAC 加签）
   - 飞书 `lark-cli`（完全兼容旧版工作流）
   - 企业微信群机器人（自动按 4KB 分片）
   - 微信个人推送（Server酱 Turbo/SC3、PushPlus）
   - Telegram Bot、SMTP 邮件、通用 HTTP JSON Webhook
5. **接入任意 LLM API**：主推 OpenAI 兼容接口，同时原生支持 Anthropic Claude；内置 **DeepSeek / 通义千问 Qwen / OpenAI / Claude / Gemini / 本地 Ollama / OpenRouter** 预设，并支持无 LLM 规则回退模式。
6. **密钥安全隔离**：所有 API Key / Webhook / Token 仅保存在本地 `.env`（`0600` 权限）或系统环境变量中，绝不入库。

---

## 快速安装

要求：**Python 3.9+**（核心仅依赖 `PyYAML`）。

### 方式一：本地可编辑安装（推荐）

```bash
pip install -e .
# 或使用 uv：
uv pip install -e .
```

安装后即可直接使用 `research-radar` 命令。

### 方式二：免安装直接运行

只要当前 Python 环境已安装 `PyYAML`（`pip install pyyaml`），无需安装包即可直接运行：

```bash
python3 -m research_radar --help
```

---

## 3 分钟上手

### 1. 交互式初始化向导

```bash
research-radar init
```

向导会依次询问：日报名称、关注主题与关键词、信息源、LLM 供应商与密钥、Obsidian Vault 路径、推送渠道和定时时间，并自动生成 `config.yaml` 与 `.env`（密钥仅写入 `.env`）。

也可以手动复制模板：

```bash
cp config.example.yaml config.yaml
cp .env.example .env
chmod 600 .env
```

### 2. 运行自检（默认安全 dry-run，不会真的发群消息）

```bash
research-radar test
```

如需实测 LLM 连通性（发送约 10 tokens 的极小测试请求）：

```bash
research-radar test --live-llm
```

如需实际向已启用渠道发一条样例消息（谨慎使用）：

```bash
research-radar test --live-notify
```

### 3. 试跑全流程（dry-run 预览）

```bash
research-radar run --dry-run
```

确认输出满意后正式运行：

```bash
research-radar run
```

### 4. 配置定时自动运行

```bash
# 查看当前平台（macOS launchd / Linux cron / Windows PowerShell）生成的定时任务
research-radar schedule show

# 安装系统定时任务（先加 --dry-run 预览）
research-radar schedule install --dry-run
research-radar schedule install

# 或者直接运行跨平台内置调度器（适合服务器 / Docker / 无 cron 权限环境）
research-radar daemon
```

---

## 常用 CLI 命令速览

| 命令 | 说明 |
|---|---|
| `research-radar init` | 交互式初始化 `config.yaml` 和 `.env` |
| `research-radar test` | 全面自检（配置、密钥权限、LLM、Obsidian、推送载荷） |
| `research-radar fetch [--json]` | 仅抓取、去重并写入缓存 `data/latest_fetch.json` |
| `research-radar run [--dry-run]` | 全流程：抓取 → 过滤去重 → LLM 总结 → Obsidian → 推送 |
| `research-radar send [--dry-run]` | 基于上次抓取缓存（或最新简报）执行总结与推送（分离模式用） |
| `research-radar daemon` | 启动内置跨平台定时调度器 |
| `research-radar schedule show\|install\|uninstall` | 预览/安装/卸载 macOS `launchd`、Linux `cron` 或 Windows 任务计划 |
| `research-radar migrate` | 从旧版 `fetch_ai_news.py` 一键生成兼容的 `config.yaml` |

---

## 从旧版脚本迁移

如果你此前使用过旧版单文件脚本（`fetch_ai_news.py` / `build_post.py`），可通过以下命令在不改动原目录的前提下生成兼容的 `config.yaml`：

```bash
research-radar migrate --source-dir /path/to/legacy-dir --output config.yaml
```

架构详情见 [docs/DESIGN.md](docs/DESIGN.md)。

---

## 开发与测试

```bash
python3 -m pytest -v
```

---

## License

MIT — 详见 [LICENSE](LICENSE)。
