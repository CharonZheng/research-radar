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
