"""Tests for config loading, .env handling, interpolation, and validation."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from research_radar.config import (
    default_config_dict,
    expand_env_vars,
    load_config,
    load_env_file,
    save_config,
    write_env_file,
)


def test_env_file_roundtrip_and_permissions(tmp_path: Path, monkeypatch):
    env_path = tmp_path / ".env"
    write_env_file(
        env_path,
        {
            "LLM_API_KEY": "sk-test-123",
            "OBSIDIAN_VAULT_PATH": "/tmp/My Vault",
        },
    )
    if os.name == "posix":
        mode = stat.S_IMODE(env_path.stat().st_mode)
        assert mode == 0o600

    # Update one key while preserving the other
    write_env_file(env_path, {"LLM_API_KEY": "sk-updated-456"})
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("OBSIDIAN_VAULT_PATH", raising=False)

    loaded = load_env_file(env_path, override=True)
    assert loaded["LLM_API_KEY"] == "sk-updated-456"
    assert loaded["OBSIDIAN_VAULT_PATH"] == "/tmp/My Vault"
    assert os.environ["LLM_API_KEY"] == "sk-updated-456"


def test_expand_env_vars_with_defaults():
    env = {"FOO": "bar"}
    data = {
        "a": "${FOO}/baz",
        "b": "${MISSING:-fallback}",
        "c": ["${FOO}", "${EMPTY}"],
    }
    res = expand_env_vars(data, env=env)
    assert res == {"a": "bar/baz", "b": "fallback", "c": ["bar", ""]}


def test_load_and_validate_config(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    cfg = default_config_dict()
    cfg["schedule"]["send"]["times"] = ["09:00", "25:99"]  # invalid time
    cfg["obsidian"]["enabled"] = True
    cfg["obsidian"]["vault_path"] = ""

    cfg_path = tmp_path / "config.yaml"
    save_config(cfg, cfg_path)

    loaded = load_config(cfg_path)
    errors, warnings = loaded.validate()
    assert any("25:99" in e for e in errors)
    assert any("obsidian.vault_path" in e for e in errors)
    assert any("LLM_API_KEY" in w for w in warnings)
