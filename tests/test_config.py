"""Tests for config loading, .env handling, interpolation, and validation."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from research_radar.config import (
    default_config_dict,
    expand_env_vars,
    load_config,
    load_env_file,
    normalize_obsidian_root_folder,
    resolve_obsidian_target,
    save_config,
    validate_obsidian_vault_path,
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


def test_obsidian_path_helpers_and_validation(tmp_path: Path):
    assert normalize_obsidian_root_folder("") == ""
    assert normalize_obsidian_root_folder("   ") == ""
    assert normalize_obsidian_root_folder("Research Radar") == "Research Radar"
    assert normalize_obsidian_root_folder("AI 热点/每日 归档/") == "AI 热点/每日 归档"

    for bad in ("../escape", "Research Radar/../../escape", "./sub", ".", "/abs/path", "C:/abs", "a\\b", "a//b", "bad*name", "bad\nname"):
        with pytest.raises(ValueError):
            normalize_obsidian_root_folder(bad)

    vault = tmp_path / "我的 Obsidian 库"
    vault.mkdir()
    assert validate_obsidian_vault_path(str(vault), required=True, reject_env_placeholder=True, check_filesystem=True) == str(vault)
    assert validate_obsidian_vault_path("", required=False) == ""
    assert validate_obsidian_vault_path("~/Documents/我的 库", required=True) == "~/Documents/我的 库"
    for bad_vault in ("relative/vault", "${OBSIDIAN_VAULT_PATH}", "/tmp/bad\npath"):
        with pytest.raises(ValueError):
            validate_obsidian_vault_path(bad_vault, required=True, reject_env_placeholder=True)
    not_dir = tmp_path / "plain.txt"
    not_dir.write_text("hi", encoding="utf-8")
    with pytest.raises(ValueError):
        validate_obsidian_vault_path(str(not_dir), required=True, check_filesystem=True)

    outside = tmp_path / "outside"
    outside.mkdir()
    symlink_dir = vault / "escape_link"
    symlink_dir.symlink_to(outside)
    with pytest.raises(ValueError):
        resolve_obsidian_target(vault, "escape_link")
    assert resolve_obsidian_target(vault, "") == vault.resolve()
    assert resolve_obsidian_target(vault, "AI 热点") == (vault / "AI 热点").resolve()
