"""Configuration and .env management for Research Radar."""

from __future__ import annotations

import os
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
WINDOWS_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
INVALID_PATH_CHARS_RE = re.compile(r'[:*?"<>|]')


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def normalize_obsidian_root_folder(value: Any) -> str:
    """Validate and normalize an optional relative subdirectory inside an Obsidian vault."""
    if not isinstance(value, str):
        raise ValueError("obsidian.root_folder must be a string.")
    if _has_control_chars(value):
        raise ValueError("obsidian.root_folder contains control characters.")
    raw = value.strip()
    if raw == "":
        return ""
    if "\\" in raw:
        raise ValueError("obsidian.root_folder must use '/' separators, not '\\'.")
    if raw.startswith("/"):
        raise ValueError("obsidian.root_folder must be a relative path inside the Vault.")
    if WINDOWS_DRIVE_PREFIX_RE.match(raw):
        raise ValueError("obsidian.root_folder must be a relative path inside the Vault.")
    trimmed = raw.rstrip("/")
    parts = trimmed.split("/")
    normalized_parts: List[str] = []
    for part in parts:
        cleaned = part.strip()
        if not cleaned:
            raise ValueError("obsidian.root_folder must not contain empty path segments.")
        if cleaned in (".", ".."):
            raise ValueError("obsidian.root_folder must not contain '.' or '..' segments.")
        if INVALID_PATH_CHARS_RE.search(cleaned):
            raise ValueError("obsidian.root_folder contains invalid path characters.")
        normalized_parts.append(cleaned)
    result = "/".join(normalized_parts)
    if len(result) > 240:
        raise ValueError("obsidian.root_folder is too long (max 240 characters).")
    return result


def validate_obsidian_vault_path(
    value: Any,
    *,
    required: bool = False,
    reject_env_placeholder: bool = False,
    check_filesystem: bool = False,
) -> str:
    """Validate an Obsidian Vault root directory string."""
    if not isinstance(value, str):
        raise ValueError("obsidian.vault_path must be a string.")
    if _has_control_chars(value):
        raise ValueError("obsidian.vault_path contains control characters.")
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise ValueError("obsidian.vault_path is empty while obsidian.enabled is true.")
        return ""
    if len(cleaned) > 1024:
        raise ValueError("obsidian.vault_path is too long (max 1024 characters).")
    if reject_env_placeholder and ENV_VAR_RE.search(cleaned):
        raise ValueError("obsidian.vault_path must be a concrete directory path.")
    is_posix_abs = cleaned.startswith("/")
    is_home = cleaned == "~" or cleaned.startswith("~/") or cleaned.startswith("~\\")
    is_win_abs = bool(WINDOWS_DRIVE_RE.match(cleaned))
    if not (is_posix_abs or is_home or is_win_abs):
        raise ValueError("obsidian.vault_path must be an absolute path or start with '~/'.")
    if check_filesystem and (is_posix_abs or is_home):
        resolved = Path(cleaned).expanduser().resolve()
        if resolved.exists() and not resolved.is_dir():
            raise ValueError("obsidian.vault_path exists but is not a directory.")
    return cleaned


def resolve_obsidian_target(vault_path: Path, root_folder: str) -> Path:
    """Resolve the Obsidian output directory and ensure it stays inside the Vault."""
    base = vault_path.expanduser().resolve()
    norm_root = normalize_obsidian_root_folder(root_folder)
    target = (base / norm_root).resolve() if norm_root else base
    try:
        target.relative_to(base)
    except ValueError:
        raise ValueError("obsidian.root_folder escapes the Obsidian vault directory.") from None
    return target


def load_env_file(env_path: Path, override: bool = False) -> Dict[str, str]:
    """Pure-stdlib .env loader (does not require python-dotenv)."""
    loaded: Dict[str, str] = {}
    if not env_path.exists() or not env_path.is_file():
        return loaded

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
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
        loaded[key] = value
        if override or key not in os.environ:
            os.environ[key] = value
    return loaded


def write_env_file(env_path: Path, values: Dict[str, str]) -> None:
    """Write or update a .env file while preserving comments and setting 0600 permissions."""
    existing_lines: List[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    remaining = dict(values)
    new_lines: List[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                val = remaining.pop(key)
                new_lines.append(f"{key}={_format_env_value(val)}")
                continue
        new_lines.append(line)

    if remaining:
        if new_lines and new_lines[-1].strip():
            new_lines.append("")
        for key, val in remaining.items():
            new_lines.append(f"{key}={_format_env_value(val)}")

    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    if os.name == "posix":
        try:
            os.chmod(env_path, 0o600)
        except OSError:
            pass


def _format_env_value(val: str) -> str:
    if any(ch in val for ch in (" ", "#", '"', "'", "\t")):
        escaped = val.replace('"', '\\"')
        return f'"{escaped}"'
    return val


def expand_env_vars(value: Any, env: Optional[Dict[str, str]] = None) -> Any:
    """Recursively expand ${VAR} and ${VAR:-default} placeholders in config data."""
    lookup = env if env is not None else os.environ
    if isinstance(value, str):
        def _replace(match: re.Match) -> str:
            var_name = match.group(1)
            default = match.group(2) if match.group(2) is not None else ""
            return lookup.get(var_name, default)

        return ENV_VAR_RE.sub(_replace, value)
    if isinstance(value, list):
        return [expand_env_vars(item, lookup) for item in value]
    if isinstance(value, dict):
        return {k: expand_env_vars(v, lookup) for k, v in value.items()}
    return value


def resolve_secret(
    cfg: Dict[str, Any],
    env_key_field: str,
    direct_field: Optional[str] = None,
    default_env: Optional[str] = None,
) -> str:
    """Resolve a secret strictly preferring environment variable referenced by `*_env`."""
    env_name = (cfg.get(env_key_field) or default_env or "").strip()
    if env_name:
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    if direct_field and cfg.get(direct_field):
        return str(cfg[direct_field]).strip()
    return ""


def default_config_dict() -> Dict[str, Any]:
    """Return a clean default configuration dictionary."""
    return {
        "app": {
            "name": "AI 热点日报",
            "language": "zh-CN",
            "timezone": "Asia/Shanghai",
            "data_dir": "./data",
            "window_days": 7,
            "recent_hours": 48,
            "dedup_days": 30,
        },
        "fetch": {
            "max_workers": 8,
            "timeout": 10,
            "connect_timeout": 5,
            "retries": 2,
            "retry_delay": 1.0,
            "arxiv_min_interval": 1.0,
        },
        "topics": [],
        "sources": [
            {
                "id": "arxiv-core",
                "type": "arxiv",
                "name": "ArXiv",
                "enabled": True,
                "categories": ["cs.AI", "cs.LG", "cs.CL"],
                "query": "",
                "max_items_per_cat": 12,
                "prefer_new": True,
            },
            {
                "id": "openai-blog",
                "type": "rss",
                "name": "OpenAI Blog",
                "enabled": True,
                "url": "https://openai.com/news/rss.xml",
                "max_items": 10,
            },
        ],
        "llm": {
            "enabled": True,
            "provider": "deepseek",
            "protocol": "openai",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key_env": "LLM_API_KEY",
            "temperature": 0.3,
            "max_tokens": 2500,
            "timeout": 120,
            "highlights_count": 3,
            "items_per_section": 4,
            "custom_prompt": "",
        },
        "schedule": {
            "mode": "combined",
            "fetch": {
                "times": ["08:30"],
                "interval_minutes": None,
            },
            "send": {
                "times": ["09:00"],
            },
            "backend": "auto",
        },
        "obsidian": {
            "enabled": False,
            "vault_path": "${OBSIDIAN_VAULT_PATH}",
            "root_folder": "Research Radar",
            "write_mode": "full_wiki",
            "dedup_by": "canonical_id",
            "update_index": True,
            "default_tags": ["research-radar"],
        },
        "notifiers": [],
    }


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


@dataclass
class AppConfig:
    raw: Dict[str, Any]
    config_path: Path
    env_path: Path
    base_dir: Path = field(init=False)

    def __post_init__(self) -> None:
        self.base_dir = self.config_path.resolve().parent

    @property
    def app(self) -> Dict[str, Any]:
        return self.raw["app"]

    @property
    def fetch(self) -> Dict[str, Any]:
        return self.raw.get("fetch") or {}

    @property
    def topics(self) -> List[Dict[str, Any]]:
        return self.raw.get("topics") or []

    @property
    def sources(self) -> List[Dict[str, Any]]:
        return self.raw.get("sources") or []

    @property
    def llm(self) -> Dict[str, Any]:
        return self.raw["llm"]

    @property
    def schedule(self) -> Dict[str, Any]:
        return self.raw["schedule"]

    @property
    def obsidian(self) -> Dict[str, Any]:
        return self.raw["obsidian"]

    @property
    def notifiers(self) -> List[Dict[str, Any]]:
        return self.raw.get("notifiers") or []

    @property
    def data_dir(self) -> Path:
        raw_dir = str(self.app.get("data_dir", "./data"))
        p = Path(raw_dir).expanduser()
        if not p.is_absolute():
            p = (self.base_dir / p).resolve()
        return p

    def obsidian_vault_path(self) -> Optional[Path]:
        raw_path = str(self.obsidian.get("vault_path") or "").strip()
        if not raw_path:
            return None
        return Path(raw_path).expanduser().resolve()

    def validate(self) -> Tuple[List[str], List[str]]:
        """Validate configuration; returns (errors, warnings)."""
        errors: List[str] = []
        warnings: List[str] = []

        enabled_sources = [s for s in self.sources if s.get("enabled", True)]
        if not enabled_sources:
            errors.append("No enabled sources configured under `sources`.")

        for src in enabled_sources:
            stype = src.get("type", "")
            sid = src.get("id", "<unnamed>")
            if stype not in ("arxiv", "rss", "web"):
                errors.append(f"Source `{sid}` has unsupported type `{stype}`.")
            elif stype == "arxiv" and not (src.get("categories") or src.get("query")):
                errors.append(f"ArXiv source `{sid}` requires `categories` or `query`.")
            elif stype in ("rss", "web") and not src.get("url"):
                errors.append(f"Source `{sid}` of type `{stype}` requires `url`.")

        # Validate fetch concurrency / timeout / retry settings
        fetch_cfg = self.fetch
        for int_key in ("max_workers", "timeout", "connect_timeout", "retries"):
            val = fetch_cfg.get(int_key)
            if val is not None:
                try:
                    if int(val) < 1:
                        errors.append(f"fetch.{int_key} must be >= 1.")
                except (TypeError, ValueError):
                    errors.append(f"fetch.{int_key} must be an integer.")
        for float_key in ("retry_delay", "arxiv_min_interval"):
            val = fetch_cfg.get(float_key)
            if val is not None:
                try:
                    if float(val) < 0:
                        errors.append(f"fetch.{float_key} must be >= 0.")
                except (TypeError, ValueError):
                    errors.append(f"fetch.{float_key} must be a number.")

        # Validate schedule times
        sched = self.schedule
        mode = sched.get("mode", "combined")
        if mode not in ("combined", "split"):
            errors.append(f"Invalid schedule.mode `{mode}` (must be combined or split).")

        for section_name in ("fetch", "send"):
            sec = sched.get(section_name) or {}
            for t in sec.get("times") or []:
                if not TIME_HHMM_RE.match(str(t)):
                    errors.append(
                        f"Invalid time `{t}` in schedule.{section_name}.times (expected HH:MM)."
                    )
            interval = sec.get("interval_minutes")
            if interval is not None:
                try:
                    if int(interval) < 5:
                        warnings.append(
                            f"schedule.{section_name}.interval_minutes={interval} is very frequent (<5 min)."
                        )
                except (TypeError, ValueError):
                    errors.append(f"schedule.{section_name}.interval_minutes must be an integer.")

        # Validate LLM
        llm = self.llm
        if llm.get("enabled", True):
            proto = llm.get("protocol", "openai")
            if proto not in ("openai", "anthropic"):
                errors.append(f"Unsupported llm.protocol `{proto}` (use openai or anthropic).")
            if not llm.get("base_url"):
                errors.append("llm.base_url is required when llm.enabled is true.")
            if not llm.get("model"):
                errors.append("llm.model is required when llm.enabled is true.")
            provider = str(llm.get("provider", "")).lower()
            api_key = resolve_secret(llm, "api_key_env", default_env="LLM_API_KEY")
            if provider not in ("ollama", "local") and not (
                provider == "custom" and str(llm.get("base_url", "")).startswith(("http://127.0.0.1:", "http://localhost:"))
            ) and not api_key:
                warnings.append(
                    f"LLM API key env `{llm.get('api_key_env', 'LLM_API_KEY')}` is not set."
                )

        # Validate Obsidian
        obs = self.obsidian
        if obs.get("enabled", False):
            vpath = self.obsidian_vault_path()
            if not vpath:
                errors.append("obsidian.vault_path is empty while obsidian.enabled is true.")
            raw_root = obs.get("root_folder")
            try:
                norm_root = normalize_obsidian_root_folder(
                    "Research Radar" if raw_root is None else raw_root
                )
                if vpath:
                    resolve_obsidian_target(vpath, norm_root)
            except ValueError as exc:
                errors.append(str(exc))
            write_mode = obs.get("write_mode", "full_wiki")
            if write_mode not in ("full_wiki", "topic_wiki", "daily_only"):
                errors.append(f"Invalid obsidian.write_mode `{write_mode}`.")

        # Validate Notifiers
        enabled_notifiers = [n for n in self.notifiers if n.get("enabled", False)]
        if not enabled_notifiers:
            warnings.append("No notification channels are enabled under `notifiers`.")

        return errors, warnings


def load_config(
    config_path: str | Path = "config.yaml",
    env_path: Optional[str | Path] = None,
) -> AppConfig:
    """Load `.env` and `config.yaml`, expanding `${VAR}` placeholders."""
    cfg_path = Path(config_path).expanduser().resolve()
    if env_path is None:
        resolved_env = cfg_path.parent / ".env"
    else:
        resolved_env = Path(env_path).expanduser().resolve()

    load_env_file(resolved_env, override=False)

    if not cfg_path.exists():
        raise FileNotFoundError(
            f"Config file not found: {cfg_path}. Run `research-radar init` to create one."
        )

    loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    if not isinstance(loaded, dict):
        raise ValueError(f"Config file must contain a YAML mapping: {cfg_path}")

    merged = _deep_merge(default_config_dict(), loaded)
    expanded = expand_env_vars(merged)
    return AppConfig(raw=expanded, config_path=cfg_path, env_path=resolved_env)


def save_config(config_dict: Dict[str, Any], config_path: str | Path) -> Path:
    """Write a config dictionary to YAML."""
    path = Path(config_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(
        config_dict,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
    path.write_text(text, encoding="utf-8")
    return path
