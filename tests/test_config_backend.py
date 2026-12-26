"""Offline tests for the local settings API and its runtime consumers."""

from __future__ import annotations

import http.client
import json
import stat
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from research_radar.config import default_config_dict, load_config, load_env_file, save_config
from research_radar.config_backend import ConfigError, ConfigStore, make_handler
from research_radar.llm.client import LLMClient
from research_radar.models import Digest
from research_radar.notifiers.feishu import FeishuAppNotifier
from research_radar.pipeline import RadarPipeline
from research_radar.scheduler.daemon import RadarDaemon


def test_config_save_and_runtime_consumers(tmp_path: Path, monkeypatch):
    config_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    initial = default_config_dict()
    initial["obsidian"]["enabled"] = False
    save_config(initial, config_path)
    store = ConfigStore(config_path, env_path)
    revision = store.read()["revision"]
    llm_secret = 'fake-llm#"\\key'
    result = store.save({
        "revision": revision,
        "llm": {"enabled": True, "provider": "glm", "base_url": "https://open.bigmodel.cn/api/paas/v4",
                "model": "custom-glm", "api_key": llm_secret},
        "topics": [{"id": "medicine", "name": "Medicine", "keywords": ["medical AI", "clinical"]}],
        "rss": [{"id": "sample-feed", "name": "Sample", "url": "https://example.org/feed.xml", "enabled": True}],
        "feishu": {"enabled": True, "app_id": "fake-app-id", "app_secret": "fake-app-secret", "chat_id": "fake-chat-id"},
        "schedule": {"timezone": "Asia/Shanghai", "send_times": ["10:15"]},
    })
    serialized = json.dumps(result)
    yaml_text = config_path.read_text()
    assert all(secret not in serialized + yaml_text for secret in (llm_secret, "fake-app-id", "fake-app-secret", "fake-chat-id"))
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600
    assert "fake-app-secret" in env_path.read_text()
    assert load_env_file(env_path, override=True)["LLM_API_KEY"] == llm_secret
    monkeypatch.setenv("FEISHU_APP_ID", "fake-app-id")
    monkeypatch.setenv("FEISHU_APP_SECRET", "fake-app-secret")
    monkeypatch.setenv("FEISHU_CHAT_ID", "fake-chat-id")
    loaded = load_config(config_path, env_path)
    assert loaded.llm["model"] == "custom-glm"
    assert loaded.topics[0]["keywords"] == ["medical AI", "clinical"]
    assert loaded.sources[-1]["url"] == "https://example.org/feed.xml"
    assert loaded.notifiers[-1]["type"] == "feishu_app"
    assert loaded.schedule["send"]["times"] == ["10:15"]
    calls = []

    def fake_llm_post(url, payload, headers=None, timeout=30):
        calls.append((url, payload, headers))
        return 200, '{"choices":[{"message":{"content":"mock summary"}}]}'

    assert LLMClient(loaded.llm, post_fn=fake_llm_post).complete("system", "user") == "mock summary"
    assert calls[0][0].endswith("/chat/completions")
    assert calls[0][1]["model"] == "custom-glm"

    def fake_feishu_post(url, payload, headers=None, timeout=30):
        calls.append((url, payload, headers))
        if "tenant_access_token" in url:
            return 200, '{"code":0,"tenant_access_token":"fake-token"}'
        return 200, '{"code":0}'

    digest = Digest(date="2026-12-26", app_name="Test", language="zh-CN", markdown="# Test")
    notifier = FeishuAppNotifier(loaded.notifiers[-1], post_fn=fake_feishu_post)
    assert notifier.send(digest, dry_run=True).dry_run
    assert notifier.send(digest).ok
    assert calls[-1][1]["receive_id"] == "fake-chat-id"
    with pytest.raises(ConfigError):
        store.save({"revision": revision, "schedule": {"timezone": "UTC", "send_times": ["11:00"]}})


def test_loopback_api_rejects_cross_site_and_invalid_requests(tmp_path: Path):
    config_path = tmp_path / "config.yaml"
    save_config(default_config_dict(), config_path)
    store = ConfigStore(config_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        port = server.server_port
        conn = http.client.HTTPConnection("127.0.0.1", port)
        conn.request("GET", "/api/config")
        response = conn.getresponse()
        data = json.loads(response.read())
        assert response.status == 200
        revision = data["revision"]
        body = json.dumps({"revision": revision, "schedule": {"timezone": "UTC", "send_times": ["12:30"]}})
        headers = {"Content-Type": "application/json", "X-Research-Radar-Request": "1"}
        conn.request("PUT", "/api/config", body, {**headers, "Origin": "https://attacker.example"})
        response = conn.getresponse()
        assert response.status == 403
        response.read()
        conn.request("PUT", "/api/config", body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        assert response.status == 403
        response.read()
        conn.request("PUT", "/api/config", body, {**headers, "Host": "attacker.example"})
        response = conn.getresponse()
        assert response.status == 403
        response.read()
        conn.request("PUT", "/api/config", body, headers)
        response = conn.getresponse()
        assert response.status == 200
        assert json.loads(response.read())["schedule"]["send_times"] == ["12:30"]
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def test_config_rejects_private_feed_and_symlink(tmp_path: Path):
    path = tmp_path / "config.yaml"
    save_config(default_config_dict(), path)
    store = ConfigStore(path)
    revision = store.read()["revision"]
    with pytest.raises(ConfigError):
        store.save({"revision": revision, "rss": [{"id": "private", "name": "Private",
                    "url": "http://127.0.0.1/feed", "enabled": True}]})
    assert store.read()["revision"] == revision
    link = tmp_path / "linked.yaml"
    link.symlink_to(path)
    with pytest.raises(ConfigError):
        ConfigStore(link)


def test_scheduler_can_apply_new_timezone_and_time(tmp_path: Path):
    path = tmp_path / "config.yaml"
    config = default_config_dict()
    config["schedule"]["send"]["times"] = ["09:00"]
    save_config(config, path)
    events = []
    pending = []
    daemon = RadarDaemon(load_config(path), lambda: None, lambda: None,
                         lambda: events.append("run"), refresh_config=lambda: pending.pop(0) if pending else None)
    now = datetime(2026, 12, 26, 2, 15, tzinfo=timezone.utc)
    assert daemon.tick(now) == []
    config["app"]["timezone"] = "Asia/Shanghai"
    config["schedule"]["send"]["times"] = ["10:15"]
    save_config(config, path)
    pending.append(load_config(path))
    assert daemon.tick(now) == ["run"]
    assert events == ["run"]


def test_saved_config_reaches_pipeline_with_mock_io(tmp_path: Path, monkeypatch):
    path = tmp_path / "config.yaml"
    config = default_config_dict()
    config["app"]["data_dir"] = str(tmp_path / "data")
    config["llm"].update({"provider": "local", "base_url": "http://127.0.0.1:11434/v1", "model": "mock-model"})
    config["sources"] = [{"id": "test-rss", "type": "rss", "name": "Test", "enabled": True,
                          "url": "https://example.org/feed.xml"}]
    config["notifiers"] = [{"id": "feishu-app", "type": "feishu_app", "enabled": True,
                            "app_id_env": "FEISHU_APP_ID", "app_secret_env": "FEISHU_APP_SECRET",
                            "chat_id_env": "FEISHU_CHAT_ID"}]
    save_config(config, path)
    monkeypatch.setenv("FEISHU_APP_ID", "fake-app-id")
    monkeypatch.setenv("FEISHU_APP_SECRET", "fake-app-secret")
    monkeypatch.setenv("FEISHU_CHAT_ID", "fake-chat-id")
    calls = []

    def fake_post(url, payload, headers=None, timeout=30):
        calls.append(url)
        if "chat/completions" in url:
            return 200, '{"choices":[{"message":{"content":"Mock summary"}}]}'
        if "tenant_access_token" in url:
            return 200, '{"code":0,"tenant_access_token":"fake-token"}'
        return 200, '{"code":0}'

    rss = "<rss><channel><item><title>Research agent</title><link>https://example.org/item</link><description>Research AI</description></item></channel></rss>"
    report = RadarPipeline(load_config(path), http_fetcher=lambda url, **kwargs: rss, post_fn=fake_post).run()
    assert report.digest.selected_items_count == 1
    assert any("chat/completions" in url for url in calls)
    assert report.notify_results[0].ok
    assert any("im/v1/messages" in url for url in calls)


@pytest.mark.parametrize("provider", ["openai", "claude", "deepseek", "glm", "minimax", "local", "custom"])
def test_supported_provider_presets(provider):
    from research_radar.llm.presets import LLM_PRESETS

    assert LLM_PRESETS[provider]["protocol"] in ("openai", "anthropic")


def test_serves_bundled_ui_meta_and_blocks_external_assets_and_traversal(tmp_path: Path):
    config_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    secret_val = "sk-never-leak-this-value"
    env_path.write_text(f'LLM_API_KEY="{secret_val}"\n', encoding="utf-8")
    save_config(default_config_dict(), config_path)
    store = ConfigStore(config_path, env_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
        for path, expected_type in (
            ("/", "text/html"),
            ("/index.html", "text/html"),
            ("/styles.css", "text/css"),
            ("/app.js", "application/javascript"),
        ):
            conn.request("GET", path)
            res = conn.getresponse()
            body = res.read().decode("utf-8")
            assert res.status == 200
            assert res.getheader("Content-Type").startswith(expected_type)
            assert res.getheader("Cache-Control") == "no-store"
            assert res.getheader("X-Content-Type-Options") == "nosniff"
            assert res.getheader("X-Frame-Options") == "DENY"
            assert "default-src 'none'" in (res.getheader("Content-Security-Policy") or "")
            assert secret_val not in body
            if path in ("/", "/index.html"):
                assert "Research Radar" in body
                assert "daemon" in body
                assert "schedule install" in body
                # No external script/stylesheet/image assets.
                assert 'src="http' not in body and "src='http" not in body
                assert 'href="http' not in body and "href='http" not in body
                assert "@import" not in body

        # /api/meta returns providers and boolean-only secret presence.
        conn.request("GET", "/api/meta")
        res = conn.getresponse()
        raw_meta = res.read().decode("utf-8")
        meta = json.loads(raw_meta)
        assert res.status == 200
        assert secret_val not in raw_meta
        assert meta["configured_secrets"]["api_key"] is True
        assert meta["configured_secrets"]["app_secret"] is False
        assert "arxiv-core" in meta["reserved_source_ids"]
        provider_ids = {p["id"] for p in meta["providers"]}
        assert {"openai", "claude", "deepseek", "glm", "minimax", "local", "custom"}.issubset(provider_ids)

        # Reject path traversal and unknown paths.
        for bad_path in ("/../config.yaml", "/%2e%2e/config.yaml", "/unknown.js"):
            conn.request("GET", bad_path)
            res = conn.getresponse()
            res.read()
            assert res.status == 404

        # Reject untrusted Host / Origin on UI and meta.
        conn.request("GET", "/api/meta", headers={"Host": "evil.example"})
        res = conn.getresponse()
        res.read()
        assert res.status == 403
        conn.request("GET", "/", headers={"Origin": "https://evil.example"})
        res = conn.getresponse()
        res.read()
        assert res.status == 403
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def test_omitting_secrets_preserves_existing_env_values(tmp_path: Path):
    config_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    save_config(default_config_dict(), config_path)
    store = ConfigStore(config_path, env_path)
    rev1 = store.read()["revision"]
    store.save({
        "revision": rev1,
        "llm": {"enabled": True, "provider": "deepseek", "base_url": "https://api.deepseek.com/v1",
                "model": "deepseek-chat", "api_key": "initial-llm-key"},
        "feishu": {"enabled": True, "app_id": "init-app", "app_secret": "init-secret", "chat_id": "init-chat"},
    })
    rev2 = store.read()["revision"]
    # Omit api_key, app_id, chat_id; update only app_secret.
    store.save({
        "revision": rev2,
        "llm": {"enabled": True, "provider": "openai", "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o-mini"},
        "feishu": {"enabled": True, "app_secret": "rotated-secret"},
    })
    loaded = load_env_file(env_path, override=True)
    assert loaded["LLM_API_KEY"] == "initial-llm-key"
    assert loaded["FEISHU_APP_ID"] == "init-app"
    assert loaded["FEISHU_APP_SECRET"] == "rotated-secret"
    assert loaded["FEISHU_CHAT_ID"] == "init-chat"
    assert store.meta()["configured_secrets"] == {
        "api_key": True, "app_id": True, "app_secret": True, "chat_id": True,
    }


def test_package_data_includes_web_assets():
    from pathlib import Path as _Path
    web_dir = _Path(__file__).resolve().parent.parent / "research_radar" / "web"
    for name in ("index.html", "styles.css", "app.js"):
        assert (web_dir / name).is_file()


def test_obsidian_config_save_reload_preservation_and_pipeline_output(tmp_path: Path, monkeypatch):
    vault = tmp_path / "我的 Obsidian 库"
    vault.mkdir()
    outside = tmp_path / "outside dir"
    outside.mkdir()
    (vault / "escape_sym").symlink_to(outside)

    config_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    initial = default_config_dict()
    initial["app"]["data_dir"] = str(tmp_path / "data")
    initial["llm"]["enabled"] = False
    initial["obsidian"] = {
        "enabled": False,
        "vault_path": "${OBSIDIAN_VAULT_PATH}",
        "root_folder": "Research Radar",
        "write_mode": "topic_wiki",
        "dedup_by": "url",
        "update_index": False,
        "default_tags": ["custom-tag"],
    }
    initial["sources"] = [
        {"id": "test-rss", "type": "rss", "name": "Test RSS", "enabled": True, "url": "https://example.org/feed.xml"}
    ]
    save_config(initial, config_path)
    monkeypatch.delenv("OBSIDIAN_VAULT_PATH", raising=False)

    store = ConfigStore(config_path, env_path)
    meta = store.meta()
    assert meta["obsidian"]["write_mode"] == "topic_wiki"
    assert meta["obsidian"]["update_index"] is False
    assert meta["obsidian"]["default_root_folder"] == "Research Radar"
    assert meta["obsidian"]["vault_env_name"] == "OBSIDIAN_VAULT_PATH"

    rev = store.read()["revision"]
    # Invalid subpath / vault cases must fail without leaking private path
    for bad_obs in (
        {"enabled": True, "vault_path": "", "root_folder": "Research Radar"},
        {"enabled": True, "vault_path": "relative/path", "root_folder": ""},
        {"enabled": True, "vault_path": "${OBSIDIAN_VAULT_PATH}", "root_folder": ""},
        {"enabled": True, "vault_path": str(vault), "root_folder": "../escape"},
        {"enabled": True, "vault_path": str(vault), "root_folder": "/abs/escape"},
        {"enabled": True, "vault_path": str(vault), "root_folder": "a\\b"},
        {"enabled": True, "vault_path": str(vault), "root_folder": "escape_sym"},
    ):
        with pytest.raises(ConfigError) as exc_info:
            store.save({"revision": rev, "obsidian": bad_obs})
        assert str(vault) not in str(exc_info.value)

    # Save valid Chinese + space vault & subfolder
    saved = store.save({
        "revision": rev,
        "obsidian": {
            "enabled": True,
            "vault_path": str(vault),
            "root_folder": "AI 热点/每日 归档",
        },
    })
    assert saved["obsidian"] == {
        "enabled": True,
        "vault_path": str(vault),
        "root_folder": "AI 热点/每日 归档",
    }
    yaml_text = config_path.read_text(encoding="utf-8")
    assert "${OBSIDIAN_VAULT_PATH}" in yaml_text
    assert str(vault) not in yaml_text
    assert "write_mode: topic_wiki" in yaml_text
    assert "dedup_by: url" in yaml_text
    assert "update_index: false" in yaml_text
    assert "custom-tag" in yaml_text
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600
    assert load_env_file(env_path, override=True)["OBSIDIAN_VAULT_PATH"] == str(vault)

    # Omitting obsidian keeps existing config unchanged
    rev2 = saved["revision"]
    store.save({"revision": rev2, "schedule": {"timezone": "Asia/Shanghai", "send_times": ["09:30"]}})
    assert store.read()["obsidian"]["root_folder"] == "AI 热点/每日 归档"

    # Real offline pipeline run writes into the configured Chinese+space subfolder
    loaded = load_config(config_path, env_path)
    rss = "<rss><channel><item><title>Chinese Path Test</title><link>https://example.org/post1</link><description>Offline summary</description></item></channel></rss>"
    report = RadarPipeline(loaded, http_fetcher=lambda url, **kwargs: rss).run(skip_llm=True, skip_notify=True, date_str="2026-12-26")
    assert report.obsidian_report is not None
    assert (vault / "AI 热点" / "每日 归档" / "Daily" / "2026-12-26.md").is_file()
    assert not (vault / "AI 热点" / "每日 归档" / "Index.md").exists()  # update_index=False preserved
    assert not (vault / "AI 热点" / "每日 归档" / "Items").exists()     # topic_wiki preserved

    # Save explicit empty root_folder -> writes directly into vault root
    rev3 = store.read()["revision"]
    saved_root = store.save({
        "revision": rev3,
        "obsidian": {
            "enabled": True,
            "vault_path": str(vault),
            "root_folder": "",
        },
    })
    assert saved_root["obsidian"]["root_folder"] == ""
    loaded_root = load_config(config_path, env_path)
    report2 = RadarPipeline(loaded_root, http_fetcher=lambda url, **kwargs: rss).run(
        skip_llm=True, skip_notify=True, include_seen=True, date_str="2026-12-27"
    )
    assert report2.obsidian_report is not None
    assert (vault / "Daily" / "2026-12-27.md").is_file()
    assert not (vault / "Research Radar").exists()
    assert list(outside.rglob("*.md")) == []


def test_obsidian_custom_env_and_literal_migration(tmp_path: Path, monkeypatch):
    vault = tmp_path / "Custom Vault"
    vault.mkdir()
    config_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"

    # Case 1: custom ${MY_VAULT} env placeholder
    cfg = default_config_dict()
    cfg["obsidian"]["vault_path"] = "${MY_VAULT}"
    save_config(cfg, config_path)
    env_path.write_text(f'MY_VAULT="{vault}"\n', encoding="utf-8")
    store = ConfigStore(config_path, env_path)
    assert store.meta()["obsidian"]["vault_env_name"] == "MY_VAULT"
    assert store.read()["obsidian"]["vault_path"] == str(vault)
    store.save({"revision": store.read()["revision"], "obsidian": {"enabled": True, "vault_path": str(vault), "root_folder": "Notes"}})
    assert "${MY_VAULT}" in config_path.read_text(encoding="utf-8")
    assert load_env_file(env_path, override=True)["MY_VAULT"] == str(vault)

    # Case 2: literal vault_path in YAML reads back and migrates to .env on save
    cfg2 = default_config_dict()
    cfg2["obsidian"]["vault_path"] = str(vault)
    cfg2["obsidian"]["root_folder"] = "Existing Folder"
    save_config(cfg2, config_path)
    env_path.unlink()
    store2 = ConfigStore(config_path, env_path)
    assert store2.meta()["obsidian"]["vault_path_source"] == "literal"
    assert store2.read()["obsidian"]["vault_path"] == str(vault)
    store2.save({"revision": store2.read()["revision"], "obsidian": {"enabled": True, "vault_path": str(vault), "root_folder": "Existing Folder"}})
    assert "${OBSIDIAN_VAULT_PATH}" in config_path.read_text(encoding="utf-8")
    assert str(vault) not in config_path.read_text(encoding="utf-8")
    assert load_env_file(env_path, override=True)["OBSIDIAN_VAULT_PATH"] == str(vault)
