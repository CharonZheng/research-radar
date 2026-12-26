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

from research_radar.config import TIME_HHMM_RE, default_config_dict
from research_radar.llm.presets import LLM_PRESETS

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

    def read(self) -> Dict[str, Any]:
        with self.lock:
            raw, revision = self._raw()
        defaults = default_config_dict()
        llm = {**defaults["llm"], **(raw.get("llm") or {})}
        schedule = {**defaults["schedule"], **(raw.get("schedule") or {})}
        app = {**defaults["app"], **(raw.get("app") or {})}
        feishu = next((n for n in raw.get("notifiers", []) if n.get("type") == "feishu_app"), {})
        return {
            "revision": revision,
            "llm": {key: llm[key] for key in ("enabled", "provider", "protocol", "base_url", "model")},
            "topics": [{key: t.get(key, [] if key == "keywords" else "") for key in ("id", "name", "keywords")} for t in raw.get("topics", [])],
            "rss": [{key: s.get(key) for key in ("id", "name", "url", "enabled")}
                    for s in raw.get("sources", defaults["sources"]) if s.get("type") == "rss"],
            "feishu": {"enabled": bool(feishu.get("enabled", False))},
            "schedule": {"timezone": app["timezone"], "send_times": (schedule.get("send") or {}).get("times", ["09:00"])},
            "secret_fields": list(ENV_NAMES),
        }

    def save(self, body: Any) -> Dict[str, Any]:
        payload = _fields(body, {"revision", "llm", "topics", "rss", "feishu", "schedule"}, "request")
        with self.lock:
            raw, revision = self._raw()
            if payload.get("revision") != revision:
                raise ConfigError("Configuration changed; reload before saving")
            secrets: Dict[str, str] = {}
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
                    secrets[ENV_NAMES["api_key"]] = _text(item["api_key"], "api_key", 4096)
            if "topics" in payload:
                if not isinstance(payload["topics"], list) or len(payload["topics"]) > 100:
                    raise ConfigError("Invalid topics")
                old = {t.get("id"): t for t in raw.get("topics", [])}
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
                old_sources = raw.get("sources", default_config_dict()["sources"])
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
            if "feishu" in payload:
                item = _fields(payload["feishu"], {"enabled", "app_id", "app_secret", "chat_id"}, "feishu")
                if not isinstance(item.get("enabled"), bool):
                    raise ConfigError("Invalid feishu.enabled")
                ns = raw.get("notifiers", [])
                existing = next((n for n in ns if n.get("type") == "feishu_app"), None)
                if existing is None:
                    existing = {"id": "feishu-app", "type": "feishu_app"}
                    ns.append(existing)
                existing.update({"enabled": item["enabled"], "app_id_env": ENV_NAMES["app_id"],
                                 "app_secret_env": ENV_NAMES["app_secret"], "chat_id_env": ENV_NAMES["chat_id"]})
                raw["notifiers"] = ns
                for key in ("app_id", "app_secret", "chat_id"):
                    if key in item:
                        secrets[ENV_NAMES[key]] = _text(item[key], key, 4096)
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
            if secrets:
                lines = self.env_path.read_text(encoding="utf-8").splitlines() if self.env_path.exists() else []
                if any("\n" in v or "\r" in v for v in secrets.values()):
                    raise ConfigError("Invalid secret")
                kept = [line for line in lines if line.split("=", 1)[0].strip() not in secrets]
                kept.extend(f"{key}={json.dumps(value, ensure_ascii=False)}" for key, value in secrets.items())
                _atomic_write(self.env_path, "\n".join(kept) + "\n")
            _atomic_write(self.config_path, candidate)
        return self.read()


def make_handler(store: ConfigStore):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ResearchRadarConfig/1"

        def log_message(self, format: str, *args: Any) -> None:
            return  # Never log request bodies or credentials.

        def _response(self, status: int, data: Dict[str, Any]) -> None:
            content = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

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
    server.serve_forever()
