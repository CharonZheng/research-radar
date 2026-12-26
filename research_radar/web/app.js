(() => {
  "use strict";

  const ID_RE = /^[a-z][a-z0-9_-]{0,63}$/;
  const TIME_RE = /^([01]\d|2[0-3]):([0-5]\d)$/;
  const ENV_PLACEHOLDER_RE = /\$\{[A-Za-z_][A-Za-z0-9_]*(?::-[^}]*)?\}/;
  const WINDOWS_DRIVE_RE = /^[A-Za-z]:[\\/]/;
  const WINDOWS_DRIVE_PREFIX_RE = /^[A-Za-z]:/;
  const INVALID_PATH_CHARS_RE = /[:*?"<>|]/;
  const OBSIDIAN_MODE_LABELS = {
    full_wiki: "完整 Wiki",
    topic_wiki: "主题 Wiki",
    daily_only: "仅日报",
  };
  const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "::1"]);
  const PRIMARY_PROVIDERS = ["deepseek", "openai", "claude", "glm", "minimax", "local", "custom"];
  const PROVIDER_DISPLAY = {
    deepseek: "DeepSeek",
    openai: "OpenAI",
    claude: "Claude",
    glm: "GLM",
    minimax: "MiniMax",
    local: "本地模型",
    custom: "自定义",
    qwen: "Qwen",
    gemini: "Gemini",
    ollama: "Ollama",
    openrouter: "OpenRouter",
  };
  const SECRET_LABELS = {
    api_key: "API Key",
    app_id: "飞书 App ID",
    app_secret: "飞书 App Secret",
    chat_id: "飞书会话 ID",
  };
  const SECRET_INPUT_IDS = {
    api_key: "llm-api-key",
    app_id: "feishu-app-id",
    app_secret: "feishu-app-secret",
    chat_id: "feishu-chat-id",
  };
  const ERROR_MAP = [
    ["Configuration changed; reload before saving", "配置已在其他进程或终端被修改（revision 已过期）。请先重新加载最新配置后再保存。"],
    ["Direct secrets in YAML are unsupported by the settings API", "config.yaml 中存在明文密钥字段，后端拒绝保存。请先将敏感字段移至 .env。"],
    ["Invalid or duplicate rss.id", "RSS 源 ID 格式非法，或与现有 RSS / 其他信息源（如 arxiv-core）冲突。"],
    ["Invalid or duplicate topic.id", "主题 ID 格式非法或存在重复（仅限小写字母开头，含小写字母、数字、下划线或短横线）。"],
    ["Local provider requires a loopback URL", "local 本地模型预设要求 API 地址使用本机回环地址（127.0.0.1 / localhost / ::1）。"],
    ["Unknown timezone", "无法识别的时区名称，请填写标准 IANA 时区（例如 Asia/Shanghai 或 UTC）。"],
    ["Invalid send_times", "推送时间格式无效，请使用 24 小时制 HH:MM（至少保留 1 个时间点）。"],
    ["Invalid rss URL", "RSS 地址必须为公网 HTTPS URL，不能使用 HTTP、localhost 或内网 IP。"],
    ["Invalid llm.base_url URL", "LLM API 地址无效：非本机端点须使用 HTTPS，且不能包含用户名、密码或锚点。"],
    ["obsidian.vault_path is empty while obsidian.enabled is true", "启用 Obsidian 输出时，Vault 根目录路径不能为空。"],
    ["obsidian.vault_path must be an absolute path", "Vault 根目录必须是绝对路径（/ 开头、Windows 盘符）或 ~/ 开头。"],
    ["obsidian.vault_path must be a concrete directory path", "Vault 根目录请填写具体路径，不要填写 ${...} 占位符。"],
    ["obsidian.vault_path exists but is not a directory", "指定的 Vault 根目录已存在但不是文件夹。"],
    ["obsidian.vault_path contains control characters", "Vault 根目录包含非法控制字符。"],
    ["obsidian.vault_path is too long", "Vault 根目录路径过长（最多 1024 字符）。"],
    ["obsidian.root_folder must use '/' separators", "库内保存子目录请使用 / 作为分隔符，不要使用反斜杠 \\。"],
    ["obsidian.root_folder must be a relative path", "库内保存子目录必须是相对于 Vault 根目录的路径，不能以 / 或盘符开头。"],
    ["obsidian.root_folder must not contain '.' or '..' segments", "库内保存子目录不能包含 . 或 .. 越界路径段。"],
    ["obsidian.root_folder must not contain empty path segments", "库内保存子目录不能包含空路径段（如 //）。"],
    ["obsidian.root_folder contains invalid path characters", "库内保存子目录包含非法文件名字符（:*?\"<>|）。"],
    ["obsidian.root_folder contains control characters", "库内保存子目录包含非法控制字符。"],
    ["obsidian.root_folder is too long", "库内保存子目录过长（最多 240 字符）。"],
    ["obsidian.root_folder escapes the Obsidian vault directory", "库内保存子目录（含符号链接目标）超出了 Vault 根目录边界，已拒绝。"],
    ["Unsupported provider", "不支持的模型服务商预设。"],
    ["Forbidden origin or host", "请求来源被本机安全策略拒绝。请通过 http://127.0.0.1:<端口>/ 直接打开配置台。"],
    ["JSON request header required", "请求头校验失败，请刷新页面后重试。"],
    ["Invalid request size", "提交的配置体积超出 64KB 限制，请精简关键词或订阅源数量。"],
    ["Refusing symlink configuration path", "拒绝写入符号链接路径。"],
  ];

  const state = {
    loaded: false,
    saving: false,
    revision: "",
    baseline: "",
    dirty: false,
    staleRevision: false,
    meta: {
      providers: [],
      configured_secrets: { api_key: false, app_id: false, app_secret: false, chat_id: false },
      secret_env_names: {},
      reserved_source_ids: [],
      other_source_types: [],
      other_notifiers: [],
      direct_secret_warning: false,
      common_timezones: [],
      obsidian: {
        write_mode: "full_wiki",
        update_index: true,
        default_root_folder: "Research Radar",
        vault_env_name: "OBSIDIAN_VAULT_PATH",
        vault_path_source: "default",
      },
      config_filename: "config.yaml",
      env_filename: ".env",
    },
    llm: {
      enabled: true,
      provider: "deepseek",
      protocol: "openai",
      base_url: "https://api.deepseek.com/v1",
      model: "deepseek-chat",
    },
    topics: [],
    rss: [],
    obsidian: {
      enabled: false,
      vault_path: "",
      root_folder: "Research Radar",
    },
    feishu: { enabled: false },
    schedule: { timezone: "Asia/Shanghai", send_times: ["09:00"] },
    secrets: { api_key: "", app_id: "", app_secret: "", chat_id: "" },
    providerDrafts: {},
  };

  let toastTimer = null;
  let idSeq = 1;

  const $ = (id) => document.getElementById(id);

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [key, val] of Object.entries(attrs)) {
      if (val === undefined || val === null || val === false) continue;
      if (key === "class") {
        node.className = val;
      } else if (key === "text") {
        node.textContent = val;
      } else if (key === "checked") {
        node.checked = Boolean(val);
      } else if (key === "disabled") {
        node.disabled = Boolean(val);
      } else if (key === "value") {
        node.value = val;
      } else {
        node.setAttribute(key, String(val));
      }
    }
    for (const child of children) {
      if (child === null || child === undefined) continue;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }

  function showToast(message, type = "info") {
    const toast = $("toast");
    toast.textContent = message;
    toast.className = `toast ${type === "success" ? "is-success" : type === "error" ? "is-error" : ""}`;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toast.classList.add("hidden");
    }, 3400);
  }

  function translateError(rawMessage) {
    if (!rawMessage || typeof rawMessage !== "string") {
      return "请求失败，请检查本机服务是否仍在运行。";
    }
    for (const [needle, zh] of ERROR_MAP) {
      if (rawMessage.includes(needle)) return zh;
    }
    if (rawMessage.startsWith("Invalid ")) {
      return `字段校验未通过（${rawMessage.slice(8)}）。`;
    }
    return "配置处理失败，请检查输入内容后重试。";
  }

  function showAlert(title, message, items = [], showReload = false) {
    $("alert-title").textContent = title;
    $("alert-message").textContent = message;
    const list = $("alert-list");
    list.textContent = "";
    if (items.length > 0) {
      for (const item of items) {
        list.appendChild(el("li", { text: item }));
      }
      list.classList.remove("hidden");
    } else {
      list.classList.add("hidden");
    }
    $("btn-alert-reload").classList.toggle("hidden", !showReload);
    $("alert-banner").classList.remove("hidden");
    $("alert-banner").scrollIntoView({ behavior: "auto", block: "start" });
  }

  function hideAlert() {
    $("alert-banner").classList.add("hidden");
    state.staleRevision = false;
  }

  function clearFieldErrors() {
    for (const node of document.querySelectorAll(".field-error")) {
      node.textContent = "";
      node.classList.add("hidden");
    }
    for (const input of document.querySelectorAll(".is-invalid")) {
      input.classList.remove("is-invalid");
    }
  }

  function setFieldError(errorId, inputId, message) {
    const errNode = $(errorId);
    if (errNode) {
      errNode.textContent = message;
      errNode.classList.remove("hidden");
    }
    const input = inputId ? $(inputId) : null;
    if (input) input.classList.add("is-invalid");
  }

  function getProvider(providerId) {
    return state.meta.providers.find((p) => p.id === providerId) || {
      id: providerId,
      label: PROVIDER_DISPLAY[providerId] || providerId,
      protocol: providerId === "claude" ? "anthropic" : "openai",
      base_url: "",
      model: "",
      api_key_required: providerId !== "local" && providerId !== "ollama" && providerId !== "custom",
      notes: "",
    };
  }

  function isLoopbackHost(hostname) {
    const clean = hostname.replace(/^\[|\]$/g, "").toLowerCase();
    return LOOPBACK_HOSTS.has(clean);
  }

  function isPrivateOrLocalHostname(hostname) {
    const clean = hostname.replace(/^\[|\]$/g, "").toLowerCase();
    if (clean === "localhost" || clean === "localhost.localdomain" || clean.endsWith(".local") || clean.endsWith(".internal")) {
      return true;
    }
    if (clean === "::1" || clean === "::" || clean.startsWith("fc") || clean.startsWith("fd") || clean.startsWith("fe80:")) {
      return true;
    }
    const ipv4 = clean.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
    if (ipv4) {
      const octets = ipv4.slice(1).map(Number);
      if (octets.some((n) => n < 0 || n > 255)) return true;
      const [a, b] = octets;
      if (a === 0 || a === 10 || a === 127) return true;
      if (a === 169 && b === 254) return true;
      if (a === 172 && b >= 16 && b <= 31) return true;
      if (a === 192 && b === 168) return true;
      if (a === 100 && b >= 64 && b <= 127) return true;
    }
    return false;
  }

  function validateUrl(raw, { allowLocalHttp = false, requireLoopback = false } = {}) {
    const val = (raw || "").trim();
    if (!val) return "地址不能为空";
    if (val.length > 2048 || /[\u0000-\u001f]/.test(val)) return "地址包含非法字符或过长";
    let parsed;
    try {
      parsed = new URL(val);
    } catch {
      return "请输入有效的完整 URL（含 https:// 或 http://）";
    }
    if (parsed.username || parsed.password || parsed.hash) {
      return "地址不能包含用户名、密码或 # 锚点";
    }
    if (allowLocalHttp) {
      if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
        return "仅支持 https:// 或本机 http://";
      }
      if (parsed.protocol === "http:" && !isLoopbackHost(parsed.hostname)) {
        return "非本机地址必须使用 HTTPS，仅 localhost / 127.0.0.1 / ::1 允许 HTTP";
      }
      if (requireLoopback && !isLoopbackHost(parsed.hostname)) {
        return "local 本地模型预设要求使用本机地址（127.0.0.1 / localhost / ::1）";
      }
    } else {
      if (parsed.protocol !== "https:") return "RSS 订阅地址必须使用 HTTPS";
      if (isPrivateOrLocalHostname(parsed.hostname)) {
        return "RSS 订阅地址不能指向 localhost、.local/.internal 或内网 IP";
      }
    }
    return "";
  }

  function validateObsidianVaultPath(raw, required) {
    if (typeof raw !== "string") return "Vault 根目录必须是文本。";
    if (/[\u0000-\u001f\u007f]/.test(raw)) return "Vault 根目录包含非法控制字符。";
    const cleaned = raw.trim();
    if (!cleaned) return required ? "启用 Obsidian 输出时，Vault 根目录路径不能为空。" : "";
    if (cleaned.length > 1024) return "Vault 根目录路径过长（最多 1024 字符）。";
    if (ENV_PLACEHOLDER_RE.test(cleaned)) return "请填写具体目录路径，不要填写 ${...} 占位符。";
    const isPosixAbs = cleaned.startsWith("/");
    const isHome = cleaned === "~" || cleaned.startsWith("~/") || cleaned.startsWith("~\\");
    const isWinAbs = WINDOWS_DRIVE_RE.test(cleaned);
    if (!isPosixAbs && !isHome && !isWinAbs) {
      return "Vault 根目录必须是绝对路径（/ 开头、Windows 盘符）或 ~/ 开头。";
    }
    return "";
  }

  function validateObsidianRootFolder(raw) {
    if (typeof raw !== "string") return { error: "子目录必须是文本。", normalized: "" };
    if (/[\u0000-\u001f\u007f]/.test(raw)) return { error: "子目录包含非法控制字符。", normalized: "" };
    const trimmed = raw.trim();
    if (trimmed === "") return { error: "", normalized: "" };
    if (trimmed.includes("\\")) {
      return { error: "请使用 / 作为目录分隔符，不要使用反斜杠 \\。", normalized: "" };
    }
    if (trimmed.startsWith("/")) {
      return { error: "库内保存子目录必须是相对路径，不能以 / 开头。", normalized: "" };
    }
    if (WINDOWS_DRIVE_PREFIX_RE.test(trimmed)) {
      return { error: "库内保存子目录必须是相对路径，不能包含盘符前缀。", normalized: "" };
    }
    const stripped = trimmed.replace(/\/+$/, "");
    const parts = stripped.split("/");
    const normalizedParts = [];
    for (const part of parts) {
      const cleaned = part.trim();
      if (!cleaned) return { error: "子目录不能包含空路径段（如 //）。", normalized: "" };
      if (cleaned === "." || cleaned === "..") {
        return { error: "子目录不能包含 . 或 .. 越界路径段。", normalized: "" };
      }
      if (INVALID_PATH_CHARS_RE.test(cleaned)) {
        return { error: "子目录包含非法文件名字符（:*?\"<>|）。", normalized: "" };
      }
      normalizedParts.push(cleaned);
    }
    const normalized = normalizedParts.join("/");
    if (normalized.length > 240) {
      return { error: "库内保存子目录过长（最多 240 字符）。", normalized: "" };
    }
    return { error: "", normalized };
  }

  function joinObsidianPreviewPath(vaultPath, rootFolder) {
    const cleanVault = (vaultPath || "").trim();
    if (!cleanVault) return "";
    const sep = cleanVault.includes("\\") && !cleanVault.includes("/") ? "\\" : "/";
    const base = cleanVault.replace(/[\\/]+$/, "") || cleanVault;
    if (!rootFolder) return base;
    const sub = sep === "\\" ? rootFolder.replaceAll("/", "\\") : rootFolder;
    return base === "/" ? `/${sub}` : `${base}${sep}${sub}`;
  }

  function getLocalDateIso() {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, "0");
    const d = String(now.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function serializeManagedSnapshot() {
    return JSON.stringify({
      llm: {
        enabled: state.llm.enabled,
        provider: state.llm.provider,
        base_url: state.llm.base_url.trim(),
        model: state.llm.model.trim(),
      },
      topics: state.topics.map((t) => ({
        id: t.id.trim(),
        name: t.name.trim(),
        keywords: t.keywords.map((k) => k.trim()).filter(Boolean),
      })),
      rss: state.rss.map((r) => ({
        id: r.id.trim(),
        name: r.name.trim(),
        url: r.url.trim(),
        enabled: Boolean(r.enabled),
      })),
      obsidian: {
        enabled: Boolean(state.obsidian.enabled),
        vault_path: state.obsidian.vault_path.trim(),
        root_folder: state.obsidian.root_folder.trim(),
      },
      feishu: { enabled: Boolean(state.feishu.enabled) },
      schedule: {
        timezone: state.schedule.timezone.trim(),
        send_times: [...new Set(state.schedule.send_times)].sort(),
      },
      hasSecrets: Object.fromEntries(
        Object.entries(state.secrets).map(([k, v]) => [k, v.length > 0])
      ),
    });
  }

  function updateDirtyState() {
    if (!state.loaded) return;
    state.dirty = serializeManagedSnapshot() !== state.baseline;
    const sync = $("sync-status");
    const mobileText = $("mobile-dirty-text");
    const saveBtn = $("btn-save");
    const mobileSave = $("btn-mobile-save");

    if (state.saving) {
      sync.textContent = "正在保存…";
      sync.className = "status-pill";
      mobileText.textContent = "正在保存…";
      mobileText.className = "mobile-dirty-text";
      saveBtn.disabled = true;
      mobileSave.disabled = true;
      return;
    }

    if (state.staleRevision) {
      sync.textContent = "配置需重载";
      sync.className = "status-pill is-error";
      mobileText.textContent = "外部已变更，请重载";
      mobileText.className = "mobile-dirty-text is-dirty";
      saveBtn.disabled = true;
      mobileSave.disabled = true;
      return;
    }

    if (state.dirty) {
      sync.textContent = "有未保存更改";
      sync.className = "status-pill is-dirty";
      mobileText.textContent = "有未保存更改";
      mobileText.className = "mobile-dirty-text is-dirty";
      saveBtn.disabled = false;
      mobileSave.disabled = false;
    } else {
      sync.textContent = "已与磁盘同步";
      sync.className = "status-pill is-synced";
      mobileText.textContent = "已与磁盘同步";
      mobileText.className = "mobile-dirty-text";
      saveBtn.disabled = true;
      mobileSave.disabled = true;
    }

    updateSidebarMeta();
  }

  function updateSidebarMeta() {
    $("meta-config-file").textContent = state.meta.config_filename || "config.yaml";
    $("meta-env-file").textContent = `${state.meta.env_filename || ".env"} (0600)`;
    $("meta-revision").textContent = state.revision ? state.revision.slice(0, 10) : "—";

    const llmActive = Boolean(state.llm.enabled);
    $("nav-meta-llm").textContent = llmActive ? (PROVIDER_DISPLAY[state.llm.provider] || state.llm.provider) : "关闭";
    $("dot-llm").className = `nav-dot ${llmActive ? "is-ok" : ""}`;

    $("nav-meta-topics").textContent = `${state.topics.length}`;
    $("dot-topics").className = `nav-dot ${state.topics.length > 0 ? "is-ok" : ""}`;

    const enabledRss = state.rss.filter((r) => r.enabled).length;
    $("nav-meta-rss").textContent = `${enabledRss}/${state.rss.length}`;
    $("dot-rss").className = `nav-dot ${enabledRss > 0 ? "is-ok" : ""}`;

    const obsActive = Boolean(state.obsidian.enabled);
    const obsSub = state.obsidian.root_folder.trim();
    $("nav-meta-obsidian").textContent = obsActive ? (obsSub ? "子目录" : "根目录") : "关闭";
    $("dot-obsidian").className = `nav-dot ${obsActive ? (state.obsidian.vault_path.trim() ? "is-ok" : "is-warn") : ""}`;

    const feishuActive = Boolean(state.feishu.enabled);
    $("nav-meta-feishu").textContent = feishuActive ? "启用" : "关闭";
    $("dot-feishu").className = `nav-dot ${feishuActive ? "is-ok" : ""}`;

    $("nav-meta-schedule").textContent = state.schedule.send_times.slice().sort()[0] || "—";
    $("dot-schedule").className = `nav-dot ${state.schedule.send_times.length > 0 ? "is-ok" : "is-warn"}`;
  }

  function updateSecretBadges() {
    const provider = getProvider(state.llm.provider);
    for (const field of Object.keys(SECRET_INPUT_IDS)) {
      const badge = $(`badge-${field.replace("_", "-")}`);
      const input = $(SECRET_INPUT_IDS[field]);
      const clearBtn = document.querySelector(`.clear-secret[data-target="${SECRET_INPUT_IDS[field]}"]`);
      const pending = state.secrets[field].length > 0;
      const configured = Boolean(state.meta.configured_secrets[field]);

      if (clearBtn) clearBtn.classList.toggle("hidden", !pending);
      if (pending) {
        badge.textContent = "本次将写入 .env";
        badge.className = "secret-badge is-pending";
      } else if (configured) {
        badge.textContent = "已配置 · 留空保留";
        badge.className = "secret-badge is-configured";
      } else if (field === "api_key" && !provider.api_key_required) {
        badge.textContent = "本机可留空";
        badge.className = "secret-badge";
      } else {
        badge.textContent = "未配置";
        badge.className = "secret-badge";
      }

      if (input && input.value !== state.secrets[field]) {
        input.value = state.secrets[field];
      }
    }
  }

  function clearSecretInputs() {
    for (const [field, inputId] of Object.entries(SECRET_INPUT_IDS)) {
      state.secrets[field] = "";
      const input = $(inputId);
      if (input) {
        input.value = "";
        input.type = "password";
      }
      const toggle = document.querySelector(`.toggle-visibility[data-target="${inputId}"]`);
      if (toggle) toggle.textContent = "显示";
    }
    updateSecretBadges();
  }

  function renderProviders() {
    const grid = $("provider-grid");
    const moreSelect = $("llm-more-provider");
    grid.textContent = "";
    moreSelect.textContent = "";
    moreSelect.appendChild(el("option", { value: "", text: "选择 Qwen / Gemini / Ollama / OpenRouter…" }));

    const available = new Set(state.meta.providers.map((p) => p.id));
    for (const pid of PRIMARY_PROVIDERS) {
      if (!available.has(pid)) continue;
      const preset = getProvider(pid);
      const isActive = state.llm.provider === pid;
      const btn = el(
        "button",
        {
          type: "button",
          class: `provider-card${isActive ? " is-active" : ""}`,
          role: "radio",
          "aria-checked": String(isActive),
          "data-provider": pid,
        },
        [
          el("span", { class: "provider-name", text: PROVIDER_DISPLAY[pid] || preset.label }),
          el("span", {
            class: "provider-proto",
            text: preset.protocol === "anthropic" ? "Anthropic 原生" : "OpenAI 兼容",
          }),
        ]
      );
      btn.addEventListener("click", () => selectProvider(pid));
      grid.appendChild(btn);
    }

    for (const preset of state.meta.providers) {
      if (PRIMARY_PROVIDERS.includes(preset.id)) continue;
      const opt = el("option", {
        value: preset.id,
        text: `${preset.label}（${preset.protocol === "anthropic" ? "Anthropic" : "OpenAI 兼容"}）`,
      });
      if (state.llm.provider === preset.id) opt.selected = true;
      moreSelect.appendChild(opt);
    }

    const active = getProvider(state.llm.provider);
    $("llm-protocol-badge").textContent = active.protocol === "anthropic" ? "Anthropic 原生协议" : "OpenAI 兼容协议";
    $("llm-provider-note").textContent = active.notes || "支持自定义模型名称与兼容端点地址。";
  }

  function selectProvider(pid) {
    if (state.llm.provider === pid) return;
    state.providerDrafts[state.llm.provider] = {
      base_url: state.llm.base_url,
      model: state.llm.model,
    };
    const preset = getProvider(pid);
    const savedDraft = state.providerDrafts[pid];
    state.llm.provider = pid;
    state.llm.protocol = preset.protocol;
    state.llm.base_url = savedDraft ? savedDraft.base_url : preset.base_url;
    state.llm.model = savedDraft ? savedDraft.model : preset.model;
    $("llm-base-url").value = state.llm.base_url;
    $("llm-model").value = state.llm.model;
    renderProviders();
    updateSecretBadges();
    updateDirtyState();
  }

  function renderLlm() {
    $("llm-enabled").checked = Boolean(state.llm.enabled);
    $("llm-enabled-label").textContent = state.llm.enabled ? "已启用" : "已关闭";
    $("llm-fields").classList.toggle("is-muted", !state.llm.enabled);
    $("llm-base-url").value = state.llm.base_url;
    $("llm-model").value = state.llm.model;
    renderProviders();
  }

  function makeUniqueId(prefix, existingSet) {
    let idx = 1;
    while (existingSet.has(`${prefix}-${idx}`)) idx += 1;
    return `${prefix}-${idx}`;
  }

  function slugifyId(name, fallbackPrefix, existingSet) {
    const ascii = (name || "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 48);
    if (ascii && ID_RE.test(ascii) && !existingSet.has(ascii)) return ascii;
    return makeUniqueId(fallbackPrefix, existingSet);
  }

  function renderTopics() {
    const list = $("topics-list");
    list.textContent = "";
    $("topics-count").textContent = `${state.topics.length} / 100 个主题`;
    $("topics-empty").classList.toggle("hidden", state.topics.length > 0);

    state.topics.forEach((topic, idx) => {
      const uid = topic._uid;
      const errId = el("p", { class: "field-error hidden", id: `err-topic-id-${uid}` });
      const errName = el("p", { class: "field-error hidden", id: `err-topic-name-${uid}` });
      const errKw = el("p", { class: "field-error hidden", id: `err-topic-kw-${uid}` });

      const nameInput = el("input", {
        type: "text",
        class: "input",
        id: `topic-name-${uid}`,
        value: topic.name,
        placeholder: "例如：AI 智能体与推理",
        autocomplete: "off",
      });
      const idInput = el("input", {
        type: "text",
        class: "input mono",
        id: `topic-id-${uid}`,
        value: topic.id,
        placeholder: "例如：ai-agents",
        autocomplete: "off",
        spellcheck: "false",
      });

      nameInput.addEventListener("input", () => {
        topic.name = nameInput.value;
        updateDirtyState();
      });
      idInput.addEventListener("input", () => {
        topic.id = idInput.value;
        updateDirtyState();
      });

      const tagEditor = el("div", { class: "tag-editor" });
      const renderChips = () => {
        tagEditor.textContent = "";
        topic.keywords.forEach((kw, kIdx) => {
          const removeBtn = el("button", {
            type: "button",
            class: "tag-remove",
            "aria-label": `移除关键词 ${kw}`,
            text: "×",
          });
          removeBtn.addEventListener("click", () => {
            topic.keywords.splice(kIdx, 1);
            renderChips();
            updateDirtyState();
          });
          tagEditor.appendChild(el("span", { class: "tag-chip" }, [kw, removeBtn]));
        });
        const kwInput = el("input", {
          type: "text",
          class: "tag-input",
          id: `topic-kw-${uid}`,
          placeholder: topic.keywords.length === 0 ? "输入关键词后回车添加（支持逗号分隔粘贴）" : "继续添加…",
          autocomplete: "off",
        });
        const commitTokens = (rawText, refocus = true) => {
          const tokens = rawText.split(/[,，;\n]+/).map((s) => s.trim()).filter(Boolean);
          if (tokens.length === 0) return;
          for (const tok of tokens) {
            if (topic.keywords.length >= 50) break;
            if (!topic.keywords.includes(tok)) topic.keywords.push(tok);
          }
          kwInput.value = "";
          renderChips();
          updateDirtyState();
          if (refocus) {
            const refreshed = $(`topic-kw-${uid}`);
            if (refreshed) refreshed.focus();
          }
        };
        kwInput.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === "," || e.key === "，") {
            e.preventDefault();
            commitTokens(kwInput.value, true);
          } else if (e.key === "Backspace" && !kwInput.value && topic.keywords.length > 0) {
            topic.keywords.pop();
            renderChips();
            updateDirtyState();
            const refreshed = $(`topic-kw-${uid}`);
            if (refreshed) refreshed.focus();
          }
        });
        kwInput.addEventListener("blur", () => {
          if (kwInput.value.trim()) commitTokens(kwInput.value, false);
        });
        kwInput.addEventListener("paste", (e) => {
          const pasted = e.clipboardData ? e.clipboardData.getData("text") : "";
          if (/[,，;\n]/.test(pasted)) {
            e.preventDefault();
            commitTokens(kwInput.value + pasted, true);
          }
        });
        tagEditor.appendChild(kwInput);
      };
      renderChips();

      const delBtn = el("button", {
        type: "button",
        class: "btn-delete",
        text: "删除",
        "aria-label": `删除主题 ${topic.name || idx + 1}`,
      });
      delBtn.addEventListener("click", () => {
        state.topics.splice(idx, 1);
        renderTopics();
        updateDirtyState();
      });

      const card = el("div", { class: "item-card" }, [
        el("div", { class: "item-card-head" }, [
          el("span", { class: "item-index", text: `主题 #${idx + 1}` }),
          delBtn,
        ]),
        el("div", { class: "grid-2" }, [
          el("div", { class: "field-group" }, [
            el("label", { for: `topic-name-${uid}`, text: "主题名称" }),
            nameInput,
            errName,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { for: `topic-id-${uid}`, text: "唯一标识 ID" }),
            idInput,
            errId,
          ]),
        ]),
        el("div", { class: "field-group" }, [
          el("label", { for: `topic-kw-${uid}`, text: "匹配关键词" }),
          tagEditor,
          errKw,
        ]),
      ]);
      list.appendChild(card);
    });
  }

  function renderRss() {
    const list = $("rss-list");
    list.textContent = "";
    $("rss-count").textContent = `${state.rss.length} / 100 个 RSS 源`;
    $("rss-empty").classList.toggle("hidden", state.rss.length > 0);

    const others = state.meta.other_source_types || [];
    $("other-source-types").textContent = others.length > 0 ? others.join(" / ") : "无";

    state.rss.forEach((source, idx) => {
      const uid = source._uid;
      const errName = el("p", { class: "field-error hidden", id: `err-rss-name-${uid}` });
      const errId = el("p", { class: "field-error hidden", id: `err-rss-id-${uid}` });
      const errUrl = el("p", { class: "field-error hidden", id: `err-rss-url-${uid}` });

      const toggleInput = el("input", { type: "checkbox", checked: source.enabled });
      const toggleText = el("span", { class: "switch-text", text: source.enabled ? "已启用" : "已停用" });
      toggleInput.addEventListener("change", () => {
        source.enabled = toggleInput.checked;
        toggleText.textContent = source.enabled ? "已启用" : "已停用";
        card.classList.toggle("is-disabled", !source.enabled);
        updateDirtyState();
      });

      const nameInput = el("input", {
        type: "text",
        class: "input",
        id: `rss-name-${uid}`,
        value: source.name,
        placeholder: "例如：OpenAI Blog",
        autocomplete: "off",
      });
      const idInput = el("input", {
        type: "text",
        class: "input mono",
        id: `rss-id-${uid}`,
        value: source.id,
        placeholder: "例如：openai-blog",
        autocomplete: "off",
        spellcheck: "false",
      });
      const urlInput = el("input", {
        type: "url",
        class: "input mono",
        id: `rss-url-${uid}`,
        value: source.url,
        placeholder: "https://example.org/feed.xml",
        autocomplete: "off",
        spellcheck: "false",
      });

      nameInput.addEventListener("input", () => {
        source.name = nameInput.value;
        updateDirtyState();
      });
      idInput.addEventListener("input", () => {
        source.id = idInput.value;
        updateDirtyState();
      });
      urlInput.addEventListener("input", () => {
        source.url = urlInput.value;
        updateDirtyState();
      });

      const delBtn = el("button", {
        type: "button",
        class: "btn-delete",
        text: "删除",
        "aria-label": `删除 RSS 源 ${source.name || idx + 1}`,
      });
      delBtn.addEventListener("click", () => {
        state.rss.splice(idx, 1);
        renderRss();
        updateDirtyState();
      });

      const card = el("div", { class: `item-card${source.enabled ? "" : " is-disabled"}` }, [
        el("div", { class: "item-card-head" }, [
          el("span", { class: "item-index", text: `RSS #${idx + 1}` }),
          el("div", { class: "item-actions" }, [
            el("label", { class: "switch" }, [
              toggleInput,
              el("span", { class: "switch-track" }),
              toggleText,
            ]),
            delBtn,
          ]),
        ]),
        el("div", { class: "grid-2" }, [
          el("div", { class: "field-group" }, [
            el("label", { for: `rss-name-${uid}`, text: "显示名称" }),
            nameInput,
            errName,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { for: `rss-id-${uid}`, text: "唯一标识 ID" }),
            idInput,
            errId,
          ]),
        ]),
        el("div", { class: "field-group" }, [
          el("label", { for: `rss-url-${uid}`, text: "HTTPS 订阅地址" }),
          urlInput,
          errUrl,
        ]),
      ]);
      list.appendChild(card);
    });
  }

  function updateObsidianPreview() {
    const obsMeta = state.meta.obsidian || {};
    const writeMode = obsMeta.write_mode || "full_wiki";
    const updateIndex = obsMeta.update_index !== false;
    const modeLabel = OBSIDIAN_MODE_LABELS[writeMode] || writeMode;
    const enabled = Boolean(state.obsidian.enabled);
    const rawVault = state.obsidian.vault_path;
    const rawRoot = state.obsidian.root_folder;

    const vaultErr = validateObsidianVaultPath(rawVault, enabled);
    const { error: rootErr, normalized: normRoot } = validateObsidianRootFolder(rawRoot);
    const hasVault = rawVault.trim().length > 0;

    $("obsidian-env-name").textContent = obsMeta.vault_env_name || "OBSIDIAN_VAULT_PATH";
    $("obsidian-mode-pill").textContent = `模式：${writeMode}（${modeLabel}）`;

    const vaultBadge = $("obsidian-vault-badge");
    if (vaultErr) {
      vaultBadge.textContent = "路径有误";
      vaultBadge.className = "secret-badge is-pending";
    } else if (hasVault) {
      vaultBadge.textContent = "已填写 · 存入 .env";
      vaultBadge.className = "secret-badge is-configured";
    } else {
      vaultBadge.textContent = enabled ? "必填" : "未填写";
      vaultBadge.className = enabled ? "secret-badge is-pending" : "secret-badge";
    }

    const rootBadge = $("obsidian-root-badge");
    if (rootErr) {
      rootBadge.textContent = "子路径无效";
      rootBadge.className = "pill pill-warn";
    } else if (!normRoot) {
      rootBadge.textContent = "Vault 根目录";
      rootBadge.className = "pill pill-safe";
    } else if (normRoot === (obsMeta.default_root_folder || "Research Radar")) {
      rootBadge.textContent = "默认子目录";
      rootBadge.className = "pill pill-neutral";
    } else {
      rootBadge.textContent = "自定义子目录";
      rootBadge.className = "pill pill-safe";
    }

    const previewBox = $("obsidian-preview");
    const statusPill = $("obsidian-preview-status");
    const pathEl = $("obsidian-preview-path");
    const filesEl = $("obsidian-preview-files");
    filesEl.textContent = "";

    const anyErr = vaultErr || rootErr;
    if (anyErr) {
      previewBox.className = "obsidian-preview is-error";
      statusPill.textContent = "校验未通过";
      statusPill.className = "pill pill-warn";
      pathEl.textContent = anyErr;
      return;
    }

    if (!hasVault) {
      previewBox.className = "obsidian-preview";
      statusPill.textContent = enabled ? "待填写 Vault 根目录" : "未启用 · 待填写路径";
      statusPill.className = enabled ? "pill pill-warn" : "pill pill-neutral";
      pathEl.textContent = normRoot
        ? `<Vault 根目录>/${normRoot}/`
        : "<Vault 根目录>/（直接写入 Vault 根目录）";
    } else {
      const target = joinObsidianPreviewPath(rawVault, normRoot);
      previewBox.className = enabled ? "obsidian-preview is-valid" : "obsidian-preview";
      statusPill.textContent = enabled ? "启用后将写入此位置" : "未启用 · 预览仅供参考";
      statusPill.className = enabled ? "pill pill-safe" : "pill pill-neutral";
      pathEl.textContent = normRoot ? `${target}/` : `${target}/（Vault 根目录）`;
    }

    const dateStr = getLocalDateIso();
    const prefix = normRoot ? `${normRoot}/` : "";
    const entries = [];
    if (updateIndex && (writeMode === "full_wiki" || writeMode === "topic_wiki")) {
      entries.push(["总览索引", `${prefix}Index.md`]);
    }
    entries.push(["每日简报", `${prefix}Daily/${dateStr}.md`]);
    if (writeMode === "full_wiki" || writeMode === "topic_wiki") {
      entries.push(["主题枢纽", `${prefix}Topics/<主题名>.md`]);
    }
    if (writeMode === "full_wiki") {
      entries.push(["单篇条目", `${prefix}Items/${dateStr} - <标题> (<id>).md`]);
    }
    for (const [role, relPath] of entries) {
      filesEl.appendChild(
        el("li", {}, [
          el("span", { class: "obsidian-file-role", text: `${role}：` }),
          el("code", { text: relPath }),
        ])
      );
    }
  }

  function renderObsidian() {
    $("obsidian-enabled").checked = Boolean(state.obsidian.enabled);
    $("obsidian-enabled-label").textContent = state.obsidian.enabled ? "已启用" : "已关闭";
    $("obsidian-fields").classList.toggle("is-muted", !state.obsidian.enabled);
    $("obsidian-vault-path").value = state.obsidian.vault_path;
    $("obsidian-root-folder").value = state.obsidian.root_folder;
    updateObsidianPreview();
  }

  function renderFeishu() {
    $("feishu-enabled").checked = Boolean(state.feishu.enabled);
    $("feishu-enabled-label").textContent = state.feishu.enabled ? "已启用" : "已关闭";
    const others = state.meta.other_notifiers || [];
    const note = $("other-notifiers-note");
    if (others.length > 0) {
      note.textContent = `检测到 config.yaml 中还配置了其他渠道（${others.join("、")}），保存此页时会完整保留，不会被移除。`;
      note.classList.remove("hidden");
    } else {
      note.classList.add("hidden");
    }
    updateSecretBadges();
  }

  function renderTimezones() {
    const list = $("timezone-options");
    list.textContent = "";
    for (const tz of state.meta.common_timezones || []) {
      list.appendChild(el("option", { value: tz.id, label: tz.label }));
    }
  }

  function renderSchedule() {
    $("schedule-timezone").value = state.schedule.timezone;
    const times = [...new Set(state.schedule.send_times)].sort();
    state.schedule.send_times = times;
    const wrap = $("times-list");
    wrap.textContent = "";

    times.forEach((timeVal) => {
      const btn = el("button", {
        type: "button",
        class: "time-chip-remove",
        "aria-label": `移除推送时间 ${timeVal}`,
        disabled: times.length <= 1,
        text: "×",
      });
      btn.addEventListener("click", () => {
        if (state.schedule.send_times.length <= 1) return;
        state.schedule.send_times = state.schedule.send_times.filter((t) => t !== timeVal);
        renderSchedule();
        updateDirtyState();
      });
      wrap.appendChild(el("span", { class: "time-chip" }, [timeVal, btn]));
    });

    $("schedule-summary").textContent = times.length > 0
      ? `每天 ${times.join("、")}（${state.schedule.timezone || "未填时区"}）`
      : "请至少添加 1 个时间点";
  }

  function renderDeployCommands() {
    const cfg = state.meta.config_filename || "config.yaml";
    const env = state.meta.env_filename || ".env";
    $("cmd-daemon").textContent = `research-radar daemon --config ${cfg} --env ${env}`;
    $("cmd-schedule").textContent = `research-radar schedule show --config ${cfg} && research-radar schedule install --config ${cfg}`;
    $("cmd-verify").textContent = `research-radar test --config ${cfg} --env ${env} && research-radar run --config ${cfg} --env ${env} --dry-run`;
  }

  function renderAll() {
    renderLlm();
    renderTopics();
    renderRss();
    renderObsidian();
    renderFeishu();
    renderTimezones();
    renderSchedule();
    renderDeployCommands();
    $("direct-secret-banner").classList.toggle("hidden", !state.meta.direct_secret_warning);
    updateDirtyState();
  }

  function applyConfigPayload(configData, metaData) {
    state.revision = configData.revision || "";
    if (metaData) state.meta = metaData;

    state.llm = {
      enabled: Boolean(configData.llm?.enabled),
      provider: configData.llm?.provider || "deepseek",
      protocol: configData.llm?.protocol || "openai",
      base_url: configData.llm?.base_url || "",
      model: configData.llm?.model || "",
    };
    state.providerDrafts = {
      [state.llm.provider]: { base_url: state.llm.base_url, model: state.llm.model },
    };
    state.topics = (configData.topics || []).map((t) => ({
      _uid: idSeq++,
      id: t.id || "",
      name: t.name || "",
      keywords: Array.isArray(t.keywords) ? [...t.keywords] : [],
    }));
    state.rss = (configData.rss || []).map((r) => ({
      _uid: idSeq++,
      id: r.id || "",
      name: r.name || "",
      url: r.url || "",
      enabled: r.enabled !== false,
    }));
    state.obsidian = {
      enabled: Boolean(configData.obsidian?.enabled),
      vault_path: typeof configData.obsidian?.vault_path === "string" ? configData.obsidian.vault_path : "",
      root_folder: typeof configData.obsidian?.root_folder === "string"
        ? configData.obsidian.root_folder
        : (state.meta.obsidian?.default_root_folder || "Research Radar"),
    };
    state.feishu = { enabled: Boolean(configData.feishu?.enabled) };
    state.schedule = {
      timezone: configData.schedule?.timezone || "Asia/Shanghai",
      send_times: Array.isArray(configData.schedule?.send_times) && configData.schedule.send_times.length > 0
        ? [...new Set(configData.schedule.send_times)].sort()
        : ["09:00"],
    };

    state.staleRevision = false;
    state.loaded = true;
    clearSecretInputs();
    clearFieldErrors();
    $("reload-confirm").classList.add("hidden");
    state.baseline = serializeManagedSnapshot();
    $("loading-state").classList.add("hidden");
    $("config-form").classList.remove("hidden");
    renderAll();
  }

  async function loadConfig({ showToastOnSuccess = false } = {}) {
    hideAlert();
    $("sync-status").textContent = "正在加载…";
    $("sync-status").className = "status-pill";
    try {
      const [cfgRes, metaRes] = await Promise.all([
        fetch("/api/config", { cache: "no-store" }),
        fetch("/api/meta", { cache: "no-store" }),
      ]);
      if (!cfgRes.ok) {
        const body = await cfgRes.json().catch(() => ({}));
        throw new Error(body.error || `HTTP ${cfgRes.status}`);
      }
      const cfgData = await cfgRes.json();
      const metaData = metaRes.ok ? await metaRes.json() : state.meta;
      applyConfigPayload(cfgData, metaData);
      if (showToastOnSuccess) showToast("已重新加载最新配置，密钥输入框已清空。", "success");
    } catch (err) {
      $("loading-state").classList.add("hidden");
      $("sync-status").textContent = "加载失败";
      $("sync-status").className = "status-pill is-error";
      showAlert("无法读取本机配置", translateError(err.message));
    }
  }

  function validateForm() {
    clearFieldErrors();
    const issues = [];
    let firstFocus = null;
    const record = (errId, inputId, message) => {
      issues.push(message);
      setFieldError(errId, inputId, message);
      if (!firstFocus && inputId) firstFocus = $(inputId);
    };

    if (state.meta.direct_secret_warning) {
      issues.push("config.yaml 含明文密钥字段，请先迁移到 .env 后再重载保存。");
    }

    // LLM
    const baseUrlErr = validateUrl(state.llm.base_url, {
      allowLocalHttp: true,
      requireLoopback: state.llm.provider === "local",
    });
    if (baseUrlErr) record("err-llm-base-url", "llm-base-url", `LLM API 地址：${baseUrlErr}`);
    if (!state.llm.model.trim() || state.llm.model.trim().length > 200) {
      record("err-llm-model", "llm-model", "LLM 模型名称不能为空，且不超过 200 字符。");
    }
    for (const field of Object.keys(SECRET_INPUT_IDS)) {
      const val = state.secrets[field];
      if (!val) continue;
      if (!val.trim() || val.length > 4096 || /[\u0000-\u001f]/.test(val)) {
        record(`err-${field === "api_key" ? "llm-api-key" : `feishu-${field.replace("_", "-")}`}`, SECRET_INPUT_IDS[field], `${SECRET_LABELS[field]}：不能仅含空格、换行控制字符或超过 4096 字符。`);
      }
    }

    // Topics
    const topicIds = new Set();
    if (state.topics.length > 100) issues.push("研究主题数量不能超过 100 个。");
    state.topics.forEach((t, idx) => {
      const sid = t.id.trim();
      const name = t.name.trim();
      if (!name || name.length > 200) {
        record(`err-topic-name-${t._uid}`, `topic-name-${t._uid}`, `主题 #${idx + 1}：名称不能为空（≤ 200 字符）。`);
      }
      if (!ID_RE.test(sid)) {
        record(`err-topic-id-${t._uid}`, `topic-id-${t._uid}`, `主题 #${idx + 1}：ID 须以小写字母开头，仅含小写字母、数字、_ 或 -。`);
      } else if (topicIds.has(sid)) {
        record(`err-topic-id-${t._uid}`, `topic-id-${t._uid}`, `主题 #${idx + 1}：ID「${sid}」重复。`);
      }
      topicIds.add(sid);
      if (t.keywords.length > 50 || t.keywords.some((k) => !k.trim() || k.length > 200)) {
        record(`err-topic-kw-${t._uid}`, `topic-kw-${t._uid}`, `主题 #${idx + 1}：关键词最多 50 个，且单个不超过 200 字符。`);
      }
    });

    // RSS
    const rssIds = new Set(state.meta.reserved_source_ids || []);
    if (state.rss.length > 100) issues.push("RSS 订阅源数量不能超过 100 个。");
    state.rss.forEach((r, idx) => {
      const sid = r.id.trim();
      const name = r.name.trim();
      if (!name || name.length > 200) {
        record(`err-rss-name-${r._uid}`, `rss-name-${r._uid}`, `RSS #${idx + 1}：显示名称不能为空（≤ 200 字符）。`);
      }
      if (!ID_RE.test(sid)) {
        record(`err-rss-id-${r._uid}`, `rss-id-${r._uid}`, `RSS #${idx + 1}：ID 须以小写字母开头，仅含小写字母、数字、_ 或 -。`);
      } else if (rssIds.has(sid)) {
        record(`err-rss-id-${r._uid}`, `rss-id-${r._uid}`, `RSS #${idx + 1}：ID「${sid}」与已有订阅源或其他源（如 arxiv-core）冲突。`);
      }
      rssIds.add(sid);
      const urlErr = validateUrl(r.url, { allowLocalHttp: false });
      if (urlErr) record(`err-rss-url-${r._uid}`, `rss-url-${r._uid}`, `RSS #${idx + 1}：${urlErr}`);
    });

    // Obsidian
    const vaultErr = validateObsidianVaultPath(state.obsidian.vault_path, Boolean(state.obsidian.enabled));
    if (vaultErr) record("err-obsidian-vault-path", "obsidian-vault-path", `Obsidian：${vaultErr}`);
    const { error: rootErr } = validateObsidianRootFolder(state.obsidian.root_folder);
    if (rootErr) record("err-obsidian-root-folder", "obsidian-root-folder", `Obsidian 库内子目录：${rootErr}`);

    // Schedule
    const tz = state.schedule.timezone.trim();
    if (!tz || tz.length > 100) {
      record("err-schedule-timezone", "schedule-timezone", "请填写有效的 IANA 时区名称（例如 Asia/Shanghai）。");
    }
    const times = [...new Set(state.schedule.send_times)].sort();
    if (times.length === 0 || times.length > 24 || times.some((t) => !TIME_RE.test(t))) {
      record("err-schedule-times", "new-send-time", "请保留 1～24 个有效的 24 小时制 HH:MM 推送时间。");
    }

    if (issues.length > 0 && firstFocus) {
      firstFocus.focus({ preventScroll: true });
    }
    return issues;
  }

  function buildPayload() {
    const llm = {
      enabled: Boolean(state.llm.enabled),
      provider: state.llm.provider,
      base_url: state.llm.base_url.trim(),
      model: state.llm.model.trim(),
    };
    if (state.secrets.api_key.length > 0) llm.api_key = state.secrets.api_key.trim();

    const feishu = { enabled: Boolean(state.feishu.enabled) };
    for (const key of ["app_id", "app_secret", "chat_id"]) {
      if (state.secrets[key].length > 0) feishu[key] = state.secrets[key].trim();
    }

    return {
      revision: state.revision,
      llm,
      topics: state.topics.map((t) => ({
        id: t.id.trim(),
        name: t.name.trim(),
        keywords: t.keywords.map((k) => k.trim()).filter(Boolean),
      })),
      rss: state.rss.map((r) => ({
        id: r.id.trim(),
        name: r.name.trim(),
        url: r.url.trim(),
        enabled: Boolean(r.enabled),
      })),
      obsidian: {
        enabled: Boolean(state.obsidian.enabled),
        vault_path: state.obsidian.vault_path.trim(),
        root_folder: state.obsidian.root_folder.trim(),
      },
      feishu,
      schedule: {
        timezone: state.schedule.timezone.trim(),
        send_times: [...new Set(state.schedule.send_times)].sort(),
      },
    };
  }

  async function saveConfig() {
    if (!state.loaded || state.saving) return;
    hideAlert();
    const issues = validateForm();
    if (issues.length > 0) {
      showAlert("请先修正以下校验问题", "未向本机后端写入任何内容。", issues);
      return;
    }

    state.saving = true;
    updateDirtyState();
    try {
      const payload = buildPayload();
      const res = await fetch("/api/config", {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
          "X-Research-Radar-Request": "1",
        },
        body: JSON.stringify(payload),
        cache: "no-store",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const msg = data.error || `HTTP ${res.status}`;
        const isStale = res.status === 400 && msg.includes("Configuration changed");
        if (isStale) state.staleRevision = true;
        showAlert(
          isStale ? "检测到配置版本冲突" : "保存失败",
          translateError(msg),
          [],
          isStale
        );
        return;
      }

      const metaRes = await fetch("/api/meta", { cache: "no-store" });
      const metaData = metaRes.ok ? await metaRes.json() : state.meta;
      applyConfigPayload(data, metaData);
      showToast("已安全保存至本机配置与 .env，敏感项已清空输入框。", "success");
    } catch (err) {
      showAlert("无法连接到本机配置服务", translateError(err.message));
    } finally {
      state.saving = false;
      updateDirtyState();
    }
  }

  function handleReloadClick() {
    if (state.dirty) {
      $("reload-confirm").classList.remove("hidden");
      $("reload-confirm").scrollIntoView({ behavior: "smooth", block: "nearest" });
      return;
    }
    loadConfig({ showToastOnSuccess: true });
  }

  function setupNavHighlight() {
    const sections = ["section-llm", "section-topics", "section-rss", "section-obsidian", "section-feishu", "section-schedule", "section-deploy"];
    const setActive = (id) => {
      document.querySelectorAll("[data-nav]").forEach((link) => {
        link.classList.toggle("active", link.getAttribute("data-nav") === id);
      });
    };
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible.length > 0) setActive(visible[0].target.id);
      },
      { rootMargin: "-90px 0px -60% 0px", threshold: [0, 0.2] }
    );
    sections.forEach((id) => {
      const node = $(id);
      if (node) observer.observe(node);
    });
    document.querySelectorAll("[data-nav]").forEach((link) => {
      link.addEventListener("click", () => {
        const target = link.getAttribute("data-nav");
        if (target) setActive(target);
      });
    });
  }

  function bindEvents() {
    $("btn-save").addEventListener("click", saveConfig);
    $("btn-mobile-save").addEventListener("click", saveConfig);
    $("btn-reload").addEventListener("click", handleReloadClick);
    $("btn-mobile-reload").addEventListener("click", handleReloadClick);
    $("btn-confirm-discard").addEventListener("click", () => loadConfig({ showToastOnSuccess: true }));
    $("btn-cancel-discard").addEventListener("click", () => $("reload-confirm").classList.add("hidden"));
    $("btn-alert-reload").addEventListener("click", () => loadConfig({ showToastOnSuccess: true }));
    $("btn-alert-close").addEventListener("click", hideAlert);

    $("llm-enabled").addEventListener("change", (e) => {
      state.llm.enabled = e.target.checked;
      $("llm-enabled-label").textContent = state.llm.enabled ? "已启用" : "已关闭";
      $("llm-fields").classList.toggle("is-muted", !state.llm.enabled);
      updateDirtyState();
    });

    $("llm-more-provider").addEventListener("change", (e) => {
      if (e.target.value) selectProvider(e.target.value);
    });

    $("llm-base-url").addEventListener("input", (e) => {
      state.llm.base_url = e.target.value;
      updateDirtyState();
    });

    $("llm-model").addEventListener("input", (e) => {
      state.llm.model = e.target.value;
      updateDirtyState();
    });

    $("obsidian-enabled").addEventListener("change", (e) => {
      state.obsidian.enabled = e.target.checked;
      $("obsidian-enabled-label").textContent = state.obsidian.enabled ? "已启用" : "已关闭";
      $("obsidian-fields").classList.toggle("is-muted", !state.obsidian.enabled);
      updateObsidianPreview();
      updateDirtyState();
    });

    $("obsidian-vault-path").addEventListener("input", (e) => {
      state.obsidian.vault_path = e.target.value;
      $("err-obsidian-vault-path").classList.add("hidden");
      $("obsidian-vault-path").classList.remove("is-invalid");
      updateObsidianPreview();
      updateDirtyState();
    });

    $("obsidian-root-folder").addEventListener("input", (e) => {
      state.obsidian.root_folder = e.target.value;
      $("err-obsidian-root-folder").classList.add("hidden");
      $("obsidian-root-folder").classList.remove("is-invalid");
      updateObsidianPreview();
      updateDirtyState();
    });

    $("btn-obsidian-default-folder").addEventListener("click", () => {
      const def = state.meta.obsidian?.default_root_folder || "Research Radar";
      state.obsidian.root_folder = def;
      $("obsidian-root-folder").value = def;
      $("err-obsidian-root-folder").classList.add("hidden");
      $("obsidian-root-folder").classList.remove("is-invalid");
      updateObsidianPreview();
      updateDirtyState();
    });

    $("btn-obsidian-root-empty").addEventListener("click", () => {
      state.obsidian.root_folder = "";
      $("obsidian-root-folder").value = "";
      $("err-obsidian-root-folder").classList.add("hidden");
      $("obsidian-root-folder").classList.remove("is-invalid");
      updateObsidianPreview();
      updateDirtyState();
    });

    $("feishu-enabled").addEventListener("change", (e) => {
      state.feishu.enabled = e.target.checked;
      $("feishu-enabled-label").textContent = state.feishu.enabled ? "已启用" : "已关闭";
      updateDirtyState();
    });

    // Secret inputs
    document.querySelectorAll("[data-secret-field]").forEach((input) => {
      const field = input.getAttribute("data-secret-field");
      input.addEventListener("input", () => {
        state.secrets[field] = input.value;
        updateSecretBadges();
        updateDirtyState();
      });
    });

    document.querySelectorAll(".toggle-visibility").forEach((btn) => {
      btn.addEventListener("click", () => {
        const input = $(btn.getAttribute("data-target"));
        if (!input) return;
        const showing = input.type === "text";
        input.type = showing ? "password" : "text";
        btn.textContent = showing ? "显示" : "隐藏";
      });
    });

    document.querySelectorAll(".clear-secret").forEach((btn) => {
      btn.addEventListener("click", () => {
        const input = $(btn.getAttribute("data-target"));
        if (!input) return;
        const field = input.getAttribute("data-secret-field");
        state.secrets[field] = "";
        input.value = "";
        input.type = "password";
        const toggle = document.querySelector(`.toggle-visibility[data-target="${input.id}"]`);
        if (toggle) toggle.textContent = "显示";
        updateSecretBadges();
        updateDirtyState();
      });
    });

    // Topics add
    $("btn-add-topic").addEventListener("click", () => {
      if (state.topics.length >= 100) {
        showToast("最多支持 100 个研究主题。", "error");
        return;
      }
      const existing = new Set(state.topics.map((t) => t.id.trim()));
      const newId = slugifyId("", "topic", existing);
      state.topics.push({ _uid: idSeq++, id: newId, name: "", keywords: [] });
      renderTopics();
      updateDirtyState();
      const target = $(`topic-name-${idSeq - 1}`);
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        target.focus({ preventScroll: true });
      }
    });

    // RSS add
    $("btn-add-rss").addEventListener("click", () => {
      if (state.rss.length >= 100) {
        showToast("最多支持 100 个 RSS 订阅源。", "error");
        return;
      }
      const existing = new Set([
        ...(state.meta.reserved_source_ids || []),
        ...state.rss.map((r) => r.id.trim()),
      ]);
      const newId = makeUniqueId("rss-feed", existing);
      state.rss.push({ _uid: idSeq++, id: newId, name: "", url: "", enabled: true });
      renderRss();
      updateDirtyState();
      const target = $(`rss-name-${idSeq - 1}`);
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        target.focus({ preventScroll: true });
      }
    });

    // Obsidian
    const vaultErr = validateObsidianVaultPath(state.obsidian.vault_path, Boolean(state.obsidian.enabled));
    if (vaultErr) record("err-obsidian-vault-path", "obsidian-vault-path", `Obsidian：${vaultErr}`);
    const { error: rootErr } = validateObsidianRootFolder(state.obsidian.root_folder);
    if (rootErr) record("err-obsidian-root-folder", "obsidian-root-folder", `Obsidian 库内子目录：${rootErr}`);

    // Schedule
    $("schedule-timezone").addEventListener("input", (e) => {
      state.schedule.timezone = e.target.value;
      renderSchedule();
      updateDirtyState();
    });

    document.querySelectorAll("[data-tz]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.schedule.timezone = btn.getAttribute("data-tz");
        renderSchedule();
        updateDirtyState();
      });
    });

    $("btn-add-time").addEventListener("click", () => {
      const val = ($("new-send-time").value || "").trim().slice(0, 5);
      if (!TIME_RE.test(val)) {
        setFieldError("err-schedule-times", "new-send-time", "请输入有效的 24 小时制 HH:MM 时间。");
        return;
      }
      if (state.schedule.send_times.length >= 24 && !state.schedule.send_times.includes(val)) {
        setFieldError("err-schedule-times", "new-send-time", "最多支持 24 个推送时间点。");
        return;
      }
      $("err-schedule-times").classList.add("hidden");
      $("new-send-time").classList.remove("is-invalid");
      if (!state.schedule.send_times.includes(val)) {
        state.schedule.send_times.push(val);
      }
      renderSchedule();
      updateDirtyState();
    });

    document.querySelectorAll("[data-preset-times]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.schedule.send_times = btn.getAttribute("data-preset-times").split(",").filter(Boolean);
        renderSchedule();
        updateDirtyState();
      });
    });

    // Copy command buttons
    document.querySelectorAll(".btn-copy").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const node = $(btn.getAttribute("data-copy-target"));
        if (!node) return;
        try {
          await navigator.clipboard.writeText(node.textContent);
          showToast("命令已复制到剪贴板。", "success");
        } catch {
          showToast("当前浏览器未授予剪贴板权限，请手动选中复制。", "info");
        }
      });
    });

    // Keyboard shortcut Cmd/Ctrl+S
    window.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (state.dirty && !state.saving && !state.staleRevision) saveConfig();
      } else if (e.key === "Escape") {
        $("reload-confirm").classList.add("hidden");
      }
    });

    window.addEventListener("beforeunload", (e) => {
      if (state.dirty) {
        e.preventDefault();
        e.returnValue = "";
      }
    });

    setupNavHighlight();
  }

  bindEvents();
  loadConfig();
})();
