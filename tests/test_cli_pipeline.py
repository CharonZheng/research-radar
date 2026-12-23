"""End-to-end pipeline and CLI command tests (100% offline)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from research_radar.cli import main as cli_main
from research_radar.config import default_config_dict, load_config, save_config
from research_radar.pipeline import RadarPipeline


def _rss_sample() -> str:
    now = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Frontier Agent Planning Benchmark</title>
        <link>https://example.org/posts/agent-bench</link>
        <description>Evaluating tool-using reasoning agents across 50 tasks.</description>
        <pubDate>{now}</pubDate>
      </item>
    </channel></rss>"""


def test_end_to_end_pipeline_with_obsidian_and_notifier(tmp_path: Path, monkeypatch):
    vault = tmp_path / "ObsidianVault"
    vault.mkdir()
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault))
    monkeypatch.setenv("FEISHU_WEBHOOK_URL", "https://open.feishu.cn/open-apis/bot/v2/hook/mock")

    cfg = default_config_dict()
    cfg["app"]["data_dir"] = str(tmp_path / "data")
    cfg["topics"] = [
        {"id": "agents", "name": "AI Agents", "keywords": ["agent", "planning"], "max_items": 5}
    ]
    cfg["sources"] = [
        {"id": "rss1", "type": "rss", "name": "Example Lab", "enabled": True, "url": "https://example.org/rss.xml"}
    ]
    cfg["llm"]["enabled"] = False
    cfg["obsidian"] = {
        "enabled": True,
        "vault_path": "${OBSIDIAN_VAULT_PATH}",
        "root_folder": "Research Radar",
        "write_mode": "full_wiki",
        "dedup_by": "canonical_id",
        "update_index": True,
        "default_tags": ["research-radar"],
    }
    cfg["notifiers"] = [
        {"id": "feishu-bot", "type": "feishu_webhook", "enabled": True, "format": "post"}
    ]

    cfg_path = tmp_path / "config.yaml"
    save_config(cfg, cfg_path)
    app_cfg = load_config(cfg_path)

    sent_payloads = []

    def fake_post(url, payload, headers=None, timeout=30):
        sent_payloads.append((url, payload))
        return 200, '{"code": 0}'

    pipeline = RadarPipeline(
        app_cfg,
        http_fetcher=lambda url, **kw: _rss_sample(),
        post_fn=fake_post,
    )

    # 1. Dry-run first: zero files written, zero HTTP posts
    dry_rep = pipeline.run(dry_run=True, date_str="2026-12-23")
    assert dry_rep.digest.selected_items_count == 1
    assert len(sent_payloads) == 0
    assert not (vault / "Research Radar").exists()

    # 2. Split mode: fetch -> cache -> send_latest
    fetched, errs = pipeline.fetch(save_cache=True)
    assert not errs and len(fetched) == 1

    send_rep = pipeline.send_latest(dry_run=False)
    assert send_rep.notify_results[0].ok
    assert len(sent_payloads) == 1
    assert (vault / "Research Radar" / "Index.md").exists()

    # 3. Subsequent fetch skips already-pushed item
    fetched_again, _ = pipeline.fetch(save_cache=False)
    assert len(fetched_again) == 0


def test_cli_init_test_schedule_and_migrate(tmp_path: Path, monkeypatch, capsys):
    cfg_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"

    # init --non-interactive
    rc = cli_main(["init", "--non-interactive", "--config", str(cfg_path), "--env", str(env_path)])
    assert rc == 0
    assert cfg_path.exists() and env_path.exists()

    # test (offline; LLM enabled by default without key should report FAIL until key or disabled)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    rc_test_fail = cli_main(["test", "--config", str(cfg_path), "--env", str(env_path)])
    assert rc_test_fail == 1

    # Provide key in env -> test passes!
    monkeypatch.setenv("LLM_API_KEY", "sk-dummy-key")
    rc_test_ok = cli_main(["test", "--config", str(cfg_path), "--env", str(env_path)])
    assert rc_test_ok == 0

    # schedule show
    rc_sched = cli_main(["schedule", "show", "--config", str(cfg_path), "--backend", "cron"])
    assert rc_sched == 0
    out = capsys.readouterr().out
    assert "research-radar" in out

    # migrate from actual repo root
    migrated_out = tmp_path / "migrated.yaml"
    repo_root = Path(__file__).resolve().parent.parent
    rc_mig = cli_main(["migrate", "--source-dir", str(repo_root), "--output", str(migrated_out)])
    assert rc_mig == 0
    assert migrated_out.exists()
    mig_cfg = load_config(migrated_out)
    assert mig_cfg.sources[0]["categories"] == ["cs.AI", "cs.LG", "cs.CL"]
