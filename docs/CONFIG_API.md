# Local configuration UI & API contract

This backend binds only to `127.0.0.1` and serves both the bundled local
settings page (zero external frontend assets) and the JSON configuration API.
A separate frontend on another port needs a same-origin development proxy;
cross-origin browser writes are rejected.

Start with an existing, explicit local config file:

```sh
research-radar config-api --config /path/to/config.yaml --env /path/to/.env --port 8765
```

Then open `http://127.0.0.1:8765/` in your browser.

The API and UI do not fetch sources, call LLMs, send messages, write to Obsidian,
or install scheduled tasks. Saves affect the next CLI run. A running
`research-radar daemon --config ...` detects file changes at its next poll,
reloads the configuration and `.env`, and uses the new push time and timezone.
OS schedules created by `schedule install` are static; changing their times
requires a separate deliberate reinstall, which this API never performs.

## HTTP

- `GET /`, `GET /index.html`, `GET /styles.css`, `GET /app.js` serve the
  bundled local settings UI via a strict allowlist (no arbitrary path access).
- `GET /api/meta` returns non-secret UI metadata: provider presets (from
  `LLM_PRESETS`), boolean-only `configured_secrets` presence flags,
  `reserved_source_ids`, other retained source/notifier types,
  `direct_secret_warning`, read-only `obsidian` context (`write_mode`,
  `update_index`, `default_root_folder`, `vault_env_name`,
  `vault_path_source`), and common IANA timezone labels. No secret value,
  length, or prefix is ever returned.
- `GET /api/config` returns managed fields and a `revision` SHA-256 string.
- `PUT /api/config` applies supplied managed sections. Include the latest
  `revision`, `Content-Type: application/json`, and
  `X-Research-Radar-Request: 1`. `Origin`, when present, must equal the API's
  own `http://127.0.0.1:<port>` or `http://localhost:<port>` origin. Host must
  be one of those loopback names. There is no CORS grant or cookie session.
- `400` means validation or stale revision. `403` means rejected Host, Origin,
  or write headers. `404` means unknown path. Responses include
  `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and a strict
  self-only `Content-Security-Policy` blocking external resources.

Example PUT body (sections may be omitted; `revision` is always required):

```json
{
  "revision": "<value from GET>",
  "llm": {
    "enabled": true,
    "provider": "glm",
    "base_url": "https://open.bigmodel.cn/api/paas/v4",
    "model": "my-model",
    "api_key": "<write-only value>"
  },
  "topics": [{"id": "health-ai", "name": "Health AI", "keywords": ["clinical AI"]}],
  "rss": [{"id": "lab-feed", "name": "Lab feed", "url": "https://example.org/feed.xml", "enabled": true}],
  "obsidian": {
    "enabled": true,
    "vault_path": "/path/to/My Obsidian Vault",
    "root_folder": "Research Radar"
  },
  "feishu": {
    "enabled": true,
    "app_id": "<write-only value>",
    "app_secret": "<write-only value>",
    "chat_id": "<write-only value>"
  },
  "schedule": {"timezone": "Asia/Shanghai", "send_times": ["09:00"]}
}
```

`GET` returns the same nonsecret sections, with Feishu only reporting
`enabled`. It includes `secret_fields` to identify write-only input names.
Omit a secret on PUT to retain its existing value. The API stores secrets in
the local `.env` file (mode `0600` on POSIX) and only environment variable
names in YAML. Neither response nor validation errors contain submitted
secret values. The API refuses managed saves if direct secret fields exist in
YAML. Protect `.env` and config files; both are excluded from Git by the
existing `.gitignore`.

Providers: `openai`, `claude`, `deepseek`, `glm`, `minimax`, `local`, `custom`,
plus existing `qwen`, `gemini`, `ollama`, and `openrouter`. `claude` uses native
Anthropic protocol; the others use OpenAI-compatible chat completions.
`base_url` and `model` are editable. Only loopback endpoints may use plain
HTTP. `local` requires a loopback endpoint and needs no API key. A custom
loopback endpoint can also omit a key. Provider model names and endpoint
versions may change; set the values your account supports.

Replacing `topics` or `rss` with a new list adds, edits, or removes entries.
Other source types and unmanaged topic/source settings are retained. RSS URLs
must be HTTPS and cannot directly name localhost or private IP addresses.
Timezone must be a valid IANA name, and push times use 24-hour `HH:MM`.

For `obsidian`, `vault_path` is an editable local absolute path (or `~/...` /
Windows drive path, supporting Unicode and spaces). Saves write the concrete
path to `.env` (mode `0600`, under the existing `${VAR}` name or
`OBSIDIAN_VAULT_PATH`) and keep `${...}` in `config.yaml`. Unmanaged fields
(`write_mode`, `dedup_by`, `update_index`, `default_tags`) are preserved.
`root_folder` is an optional relative subdirectory inside the Vault: omitting
the key or `null` defaults to `"Research Radar"`, while explicit `""` writes
directly to the Vault root. Paths starting with `/`, drive prefixes, `\`,
empty segments (`//`), `.` / `..`, illegal filename chars, control chars, or
symlinks resolving outside the Vault are rejected without echoing paths in
errors.

The `feishu_app` channel uses an internal Feishu app ID and secret to obtain a
tenant access token, then sends a post to `FEISHU_CHAT_ID`. The app needs
permission to send messages to that chat. Existing `feishu_webhook` and
`feishu_lark_cli` channels remain available.
