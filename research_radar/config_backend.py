"""Loopback-only configuration API for a local settings client."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from typing import Any, Dict
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from research_radar.config import (
    ENV_VAR_RE,
    TIME_HHMM_RE,
    default_config_dict,
    normalize_obsidian_root_folder,
    resolve_obsidian_target,
    validate_obsidian_vault_path,
)
from research_radar.llm.presets import LLM_PRESETS

DEFAULT_OBSIDIAN_VAULT_ENV = "OBSIDIAN_VAULT_PATH"

WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}
PROVIDER_ORDER = (
    "deepseek",
    "openai",
    "claude",
    "glm",
    "minimax",
    "local",
    "custom",
    "qwen",
    "gemini",
    "ollama",
    "openrouter",
)
COMMON_TIMEZONES = (
    {"id": "Asia/Shanghai", "label": "中国标准时间 (UTC+8)"},
    {"id": "Asia/Hong_Kong", "label": "香港时间 (UTC+8)"},
    {"id": "Asia/Taipei", "label": "台北时间 (UTC+8)"},
    {"id": "Asia/Singapore", "label": "新加坡时间 (UTC+8)"},
    {"id": "Asia/Tokyo", "label": "东京时间 (UTC+9)"},
    {"id": "Asia/Seoul", "label": "首尔时间 (UTC+9)"},
    {"id": "UTC", "label": "协调世界时 (UTC+0)"},
    {"id": "Europe/London", "label": "伦敦 (Europe/London)"},
    {"id": "Europe/Berlin", "label": "柏林 (Europe/Berlin)"},
    {"id": "America/New_York", "label": "美东 (America/New_York)"},
    {"id": "America/Los_Angeles", "label": "美西 (America/Los_Angeles)"},
)
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'"
)

ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
ENV_NAMES = {
    "api_key": "LLM_API_KEY",
    "app_id": "FEISHU_APP_ID",
    "app_secret": "FEISHU_APP_SECRET",
    "chat_id": "FEISHU_CHAT_ID",
}


class ConfigError(ValueError):
    pass


def _fields(value: Any, allowed: set[str], label: str) -> Dict[str, Any]:
    if not isinstance(value, dict) or set(value) - allowed:
        raise ConfigError(f"Invalid {label} fields")
    return value


def _text(value: Any, label: str, limit: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or any(ord(c) < 32 for c in value):
        raise ConfigError(f"Invalid {label}")
    return value.strip()


def _url(value: Any, label: str, local: bool = False) -> str:
    raw = _text(value, label, 2048)
    parts = urlsplit(raw)
    if parts.scheme not in ({"http", "https"} if local else {"https"}) or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise ConfigError(f"Invalid {label} URL")
    if parts.scheme == "http" and parts.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ConfigError(f"Invalid {label} URL")
    if not local:
        try:
            addr = ipaddress.ip_address(parts.hostname)
        except ValueError:
            if parts.hostname.lower() in {"localhost", "localhost.localdomain"} or parts.hostname.lower().endswith((".local", ".internal")):
                raise ConfigError(f"Invalid {label} URL") from None
        else:
            if not addr.is_global:
                raise ConfigError(f"Invalid {label} URL")
    return raw


def _obsidian_vault_env_name(raw_value: Any) -> str:
    if isinstance(raw_value, str):
        match = ENV_VAR_RE.fullmatch(raw_value.strip())
        if match:
            return match.group(1)
    return DEFAULT_OBSIDIAN_VAULT_ENV


def _resolve_obsidian_vault_display(raw_value: Any, env_values: Dict[str, str]) -> str:
    if not isinstance(raw_value, str):
        return ""
    stripped = raw_value.strip()
    if not stripped:
        return ""
    match = ENV_VAR_RE.fullmatch(stripped)
    if match:
        var_name = match.group(1)
        default = match.group(2) if match.group(2) is not None else ""
        return env_values.get(var_name, default)
    return stripped


def _env_line_key(line: str) -> str:
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return ""
    if stripped.startswith("export "):
        stripped = stripped[7:].strip()
    return stripped.split("=", 1)[0].strip()


def _atomic_write(path: Path, content: str, mode: int = 0o600) -> None:
    if path.is_symlink():
        raise ConfigError("Refusing symlink configuration path")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".radar-", dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(content)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class ConfigStore:
    def __init__(self, config_path: Path, env_path: Path | None = None):
        self.config_path = config_path.expanduser().absolute()
        self.env_path = (env_path.expanduser().absolute() if env_path else self.config_path.parent / ".env")
        self.lock = Lock()
        if not self.config_path.is_file() or self.config_path.is_symlink() or self.env_path.is_symlink():
            raise ConfigError("Provide an existing regular config file and non-symlink env path")

    def _raw(self) -> tuple[Dict[str, Any], str]:
        data = self.config_path.read_bytes()
        raw = yaml.safe_load(data) or {}
        if not isinstance(raw, dict):
            raise ConfigError("Config must be a YAML mapping")
        return raw, hashlib.sha256(data).hexdigest()

    def _parse_env_file_readonly(self) -> Dict[str, str]:
        """Read key/value pairs from .env without mutating os.environ."""
        values: Dict[str, str] = {}
        if not self.env_path.exists() or not self.env_path.is_file() or self.env_path.is_symlink():
            return values
        for raw_line in self.env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if not key:
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                if value[0] == '"':
                    try:
                        value = json.loads(value)
                    except ValueError:
                        value = value[1:-1]
                else:
                    value = value[1:-1]
            elif " #" in value:
                value = value.split(" #", 1)[0].strip()
            values[key] = value
        return values

    def read(self) -> Dict[str, Any]:
        with self.lock:
            raw, revision = self._raw()
            env_values = self._parse_env_file_readonly()
        defaults = default_config_dict()
        llm = {**defaults["llm"], **(raw.get("llm") or {})}
        schedule = {**defaults["schedule"], **(raw.get("schedule") or {})}
        app = {**defaults["app"], **(raw.get("app") or {})}
        obs_raw = raw.get("obsidian") or {}
        raw_root = obs_raw.get("root_folder")
        root_folder = defaults["obsidian"]["root_folder"] if raw_root is None else str(raw_root)
        vault_path = _resolve_obsidian_vault_display(obs_raw.get("vault_path"), env_values)
        feishu = next((n for n in (raw.get("notifiers") or []) if n.get("type") == "feishu_app"), {})
        sources = raw.get("sources")
        if sources is None:
            sources = defaults["sources"]
        return {
            "revision": revision,
            "llm": {key: llm[key] for key in ("enabled", "provider", "protocol", "base_url", "model")},
            "topics": [{key: t.get(key, [] if key == "keywords" else "") for key in ("id", "name", "keywords")} for t in (raw.get("topics") or [])],
            "rss": [{key: s.get(key) for key in ("id", "name", "url", "enabled")}
                    for s in sources if s.get("type") == "rss"],
            "obsidian": {
                "enabled": bool(obs_raw.get("enabled", defaults["obsidian"]["enabled"])),
                "vault_path": vault_path,
                "root_folder": root_folder,
            },
            "feishu": {"enabled": bool(feishu.get("enabled", False))},
            "schedule": {"timezone": app["timezone"], "send_times": (schedule.get("send") or {}).get("times", ["09:00"])},
            "secret_fields": list(ENV_NAMES),
        }

    def meta(self) -> Dict[str, Any]:
        with self.lock:
            raw, _ = self._raw()
            env_values = self._parse_env_file_readonly()
        defaults = default_config_dict()
        obs_raw = raw.get("obsidian") or {}
        obs = {**defaults["obsidian"], **obs_raw}
        raw_vault_cfg = obs_raw.get("vault_path")
        if isinstance(raw_vault_cfg, str) and ENV_VAR_RE.fullmatch(raw_vault_cfg.strip()):
            vault_path_source = "env"
        elif isinstance(raw_vault_cfg, str) and raw_vault_cfg.strip():
            vault_path_source = "literal"
        else:
            vault_path_source = "default"
        sources = raw.get("sources")
        if sources is None:
            sources = defaults["sources"]
        reserved_source_ids = sorted(
            str(s.get("id")) for s in sources if s.get("type") != "rss" and s.get("id")
        )
        other_source_types = sorted(
            {str(s.get("type")) for s in sources if s.get("type") and s.get("type") != "rss"}
        )
        other_notifiers = sorted(
            {str(n.get("type")) for n in (raw.get("notifiers") or []) if n.get("type") and n.get("type") != "feishu_app"}
        )
        direct_secret_warning = any(
            any(key in section for key in ("api_key", "app_secret", "chat_id", "webhook_url"))
            for section in (raw.get("llm") or {}, *(raw.get("notifiers") or []))
            if isinstance(section, dict)
        )
        configured_secrets = {
            field: bool((env_values.get(env_name) or "").strip())
            for field, env_name in ENV_NAMES.items()
        }
        providers = []
        seen = set()
        for key in (*PROVIDER_ORDER, *LLM_PRESETS.keys()):
            if key in seen or key not in LLM_PRESETS:
                continue
            seen.add(key)
            preset = LLM_PRESETS[key]
            providers.append({
                "id": key,
                "label": preset["label"],
                "protocol": preset["protocol"],
                "base_url": preset["base_url"],
                "model": preset["model"],
                "api_key_required": bool(preset.get("api_key_required", False)),
                "notes": preset.get("notes", ""),
            })
        return {
            "providers": providers,
            "configured_secrets": configured_secrets,
            "secret_env_names": dict(ENV_NAMES),
            "reserved_source_ids": reserved_source_ids,
            "other_source_types": other_source_types,
            "other_notifiers": other_notifiers,
            "direct_secret_warning": direct_secret_warning,
            "common_timezones": list(COMMON_TIMEZONES),
            "obsidian": {
                "write_mode": str(obs.get("write_mode") or "full_wiki"),
                "update_index": bool(obs.get("update_index", True)),
                "default_root_folder": defaults["obsidian"]["root_folder"],
                "vault_env_name": _obsidian_vault_env_name(raw_vault_cfg),
                "vault_path_source": vault_path_source,
            },
            "config_filename": self.config_path.name,
            "env_filename": self.env_path.name,
        }

    def save(self, body: Any) -> Dict[str, Any]:
        payload = _fields(body, {"revision", "llm", "topics", "rss", "obsidian", "feishu", "schedule"}, "request")
        with self.lock:
            raw, revision = self._raw()
            if payload.get("revision") != revision:
                raise ConfigError("Configuration changed; reload before saving")
            defaults = default_config_dict()
            env_updates: Dict[str, str] = {}
            if "llm" in payload:
                item = _fields(payload["llm"], {"enabled", "provider", "base_url", "model", "api_key"}, "llm")
                provider = _text(item.get("provider"), "provider", 40).lower()
                if provider not in LLM_PRESETS:
                    raise ConfigError("Unsupported provider")
                if not isinstance(item.get("enabled"), bool):
                    raise ConfigError("Invalid llm.enabled")
                preset = LLM_PRESETS[provider]
                base_url = _url(item.get("base_url", preset["base_url"]), "llm.base_url", local=True)
                if provider == "local" and urlsplit(base_url).hostname not in {"localhost", "127.0.0.1", "::1"}:
                    raise ConfigError("Local provider requires a loopback URL")
                model = _text(item.get("model", preset["model"]), "llm.model", 200)
                raw["llm"] = {**(raw.get("llm") or {}), "enabled": item["enabled"], "provider": provider,
                              "protocol": preset["protocol"], "base_url": base_url, "model": model, "api_key_env": ENV_NAMES["api_key"]}
                if "api_key" in item:
                    env_updates[ENV_NAMES["api_key"]] = _text(item["api_key"], "api_key", 4096)
            if "topics" in payload:
                if not isinstance(payload["topics"], list) or len(payload["topics"]) > 100:
                    raise ConfigError("Invalid topics")
                old = {t.get("id"): t for t in (raw.get("topics") or [])}
                topics = []
                for item in payload["topics"]:
                    t = _fields(item, {"id", "name", "keywords"}, "topic")
                    sid = _text(t.get("id"), "topic.id", 64)
                    if not ID_RE.fullmatch(sid) or any(x["id"] == sid for x in topics):
                        raise ConfigError("Invalid or duplicate topic.id")
                    kws = t.get("keywords")
                    if not isinstance(kws, list) or len(kws) > 50:
                        raise ConfigError("Invalid keywords")
                    topics.append({**old.get(sid, {}), "id": sid, "name": _text(t.get("name"), "topic.name"),
                                   "keywords": [_text(k, "keyword") for k in kws]})
                raw["topics"] = topics
            if "rss" in payload:
                if not isinstance(payload["rss"], list) or len(payload["rss"]) > 100:
                    raise ConfigError("Invalid rss")
                old_sources = raw.get("sources")
                if old_sources is None:
                    old_sources = default_config_dict()["sources"]
                old = {s.get("id"): s for s in old_sources if s.get("type") == "rss"}
                other = [s for s in old_sources if s.get("type") != "rss"]
                rss = []
                ids = {s.get("id") for s in other}
                for item in payload["rss"]:
                    s = _fields(item, {"id", "name", "url", "enabled"}, "rss")
                    sid = _text(s.get("id"), "rss.id", 64)
                    if not ID_RE.fullmatch(sid) or sid in ids:
                        raise ConfigError("Invalid or duplicate rss.id")
                    ids.add(sid)
                    if not isinstance(s.get("enabled"), bool):
                        raise ConfigError("Invalid rss.enabled")
                    rss.append({**old.get(sid, {}), "id": sid, "type": "rss", "name": _text(s.get("name"), "rss.name"),
                                "url": _url(s.get("url"), "rss"), "enabled": s["enabled"], "max_items": old.get(sid, {}).get("max_items", 10)})
                raw["sources"] = other + rss
            if "obsidian" in payload:
                item = _fields(payload["obsidian"], {"enabled", "vault_path", "root_folder"}, "obsidian")
                if not isinstance(item.get("enabled"), bool):
                    raise ConfigError("Invalid obsidian.enabled")
                obs_existing = dict(raw.get("obsidian") or {})
                raw_vault_cfg = obs_existing.get("vault_path")
                env_name = _obsidian_vault_env_name(raw_vault_cfg)
                existing_env = self._parse_env_file_readonly()
                if "vault_path" in item:
                    try:
                        vault_val = validate_obsidian_vault_path(
                            item["vault_path"],
                            required=item["enabled"],
                            reject_env_placeholder=True,
                            check_filesystem=True,
                        )
                    except ValueError as exc:
                        raise ConfigError(str(exc)) from None
                else:
                    vault_val = _resolve_obsidian_vault_display(raw_vault_cfg, existing_env)
                    try:
                        validate_obsidian_vault_path(
                            vault_val,
                            required=item["enabled"],
                            reject_env_placeholder=False,
                            check_filesystem=True,
                        )
                    except ValueError as exc:
                        raise ConfigError(str(exc)) from None
                if "root_folder" in item:
                    try:
                        root_folder = normalize_obsidian_root_folder(item["root_folder"])
                    except ValueError as exc:
                        raise ConfigError(str(exc)) from None
                else:
                    raw_root = obs_existing.get("root_folder")
                    try:
                        root_folder = normalize_obsidian_root_folder(
                            defaults["obsidian"]["root_folder"] if raw_root is None else raw_root
                        )
                    except ValueError as exc:
                        raise ConfigError(str(exc)) from None
                if vault_val and (vault_val.startswith("/") or vault_val.startswith("~")):
                    try:
                        resolve_obsidian_target(Path(vault_val), root_folder)
                    except ValueError as exc:
                        raise ConfigError(str(exc)) from None
                raw["obsidian"] = {
                    **obs_existing,
                    "enabled": item["enabled"],
                    "vault_path": f"${{{env_name}}}",
                    "root_folder": root_folder,
                }
                if "vault_path" in item and (vault_val or env_name in existing_env):
                    env_updates[env_name] = vault_val
            if "feishu" in payload:
                item = _fields(payload["feishu"], {"enabled", "app_id", "app_secret", "chat_id"}, "feishu")
                if not isinstance(item.get("enabled"), bool):
                    raise ConfigError("Invalid feishu.enabled")
                ns = list(raw.get("notifiers") or [])
                existing = next((n for n in ns if n.get("type") == "feishu_app"), None)
                if existing is None:
                    existing = {"id": "feishu-app", "type": "feishu_app"}
                    ns.append(existing)
                existing.update({"enabled": item["enabled"], "app_id_env": ENV_NAMES["app_id"],
                                 "app_secret_env": ENV_NAMES["app_secret"], "chat_id_env": ENV_NAMES["chat_id"]})
                raw["notifiers"] = ns
                for key in ("app_id", "app_secret", "chat_id"):
                    if key in item:
                        env_updates[ENV_NAMES[key]] = _text(item[key], key, 4096)
            if "schedule" in payload:
                item = _fields(payload["schedule"], {"timezone", "send_times"}, "schedule")
                tz = _text(item.get("timezone"), "timezone", 100)
                try:
                    ZoneInfo(tz)
                except ZoneInfoNotFoundError:
                    raise ConfigError("Unknown timezone") from None
                times = item.get("send_times")
                if not isinstance(times, list) or not times or len(times) > 24 or any(not isinstance(t, str) or not TIME_HHMM_RE.fullmatch(t) for t in times):
                    raise ConfigError("Invalid send_times")
                raw.setdefault("app", {})["timezone"] = tz
                raw.setdefault("schedule", {}).setdefault("send", {})["times"] = sorted(set(times))
            # Reject pre-existing direct secrets before writing a managed config.
            for section in (raw.get("llm") or {}, *(raw.get("notifiers") or [])):
                if any(key in section for key in ("api_key", "app_secret", "chat_id", "webhook_url")):
                    raise ConfigError("Direct secrets in YAML are unsupported by the settings API")
            candidate = yaml.safe_dump(raw, allow_unicode=True, sort_keys=False)
            if env_updates:
                lines = self.env_path.read_text(encoding="utf-8").splitlines() if self.env_path.exists() else []
                if any("\n" in v or "\r" in v for v in env_updates.values()):
                    raise ConfigError("Invalid env value")
                kept = [line for line in lines if _env_line_key(line) not in env_updates]
                kept.extend(f"{key}={json.dumps(value, ensure_ascii=False)}" for key, value in env_updates.items())
                _atomic_write(self.env_path, "\n".join(kept) + "\n")
            _atomic_write(self.config_path, candidate)
        return self.read()


def make_handler(store: ConfigStore):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ResearchRadarConfig/1"

        def log_message(self, format: str, *args: Any) -> None:
            return  # Never log request bodies or credentials.

        def _send_bytes(self, status: int, content: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def _response(self, status: int, data: Dict[str, Any]) -> None:
            content = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, content, "application/json; charset=utf-8")

        def _trusted(self, write: bool = False) -> bool:
            host = self.headers.get("Host", "")
            valid = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            origin = self.headers.get("Origin")
            if host not in valid or (origin and origin != f"http://{host}"):
                self._response(403, {"error": "Forbidden origin or host"})
                return False
            if write and (self.headers.get("Content-Type", "").split(";", 1)[0].lower() != "application/json"
                          or self.headers.get("X-Research-Radar-Request") != "1"):
                self._response(403, {"error": "JSON request header required"})
                return False
            return True

        def do_GET(self) -> None:
            if not self._trusted():
                return
            if self.path in STATIC_FILES:
                filename, content_type = STATIC_FILES[self.path]
                target = (WEB_DIR / filename).resolve()
                if target.parent != WEB_DIR.resolve() or not target.is_file():
                    self._response(404, {"error": "Not found"})
                    return
                self._send_bytes(200, target.read_bytes(), content_type)
                return
            if self.path == "/api/meta":
                try:
                    result = store.meta()
                except Exception:
                    self._response(500, {"error": "Metadata read failed"})
                    return
                self._response(200, result)
                return
            if self.path != "/api/config":
                self._response(404, {"error": "Not found"})
                return
            try:
                result = store.read()
            except Exception:
                self._response(500, {"error": "Configuration read failed"})
                return
            self._response(200, result)

        def do_PUT(self) -> None:
            if not self._trusted(write=True):
                return
            if self.path != "/api/config":
                self._response(404, {"error": "Not found"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    raise ConfigError("Invalid request size")
                data = json.loads(self.rfile.read(size))
                result = store.save(data)
            except (ConfigError, ValueError, json.JSONDecodeError) as exc:
                self._response(400, {"error": str(exc)})
                return
            except Exception:
                self._response(500, {"error": "Configuration save failed"})
                return
            self._response(200, result)

    return Handler


def serve(config_path: Path, env_path: Path | None = None, port: int = 8765) -> None:
    store = ConfigStore(config_path, env_path)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(store))
    bound_port = server.server_port
    print(f"Research Radar local settings UI running at: http://127.0.0.1:{bound_port}/")
    print("Bound to loopback only (127.0.0.1). Secrets are stored in .env (0600) and never returned.")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
