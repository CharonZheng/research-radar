"""Offline unit tests for concurrent fetching, failure isolation, ArXiv rate limiting,
HTTP timeout/retry/proxy flags, config validation, and CLI output compatibility."""

from __future__ import annotations

import subprocess
import threading
import time
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Tuple

import pytest

from research_radar import http_client
from research_radar.cli import main as cli_main
from research_radar.config import default_config_dict, load_config, save_config
from research_radar.http_client import HostRateLimiter, HostRateRule, http_get
from research_radar.models import NewsItem
from research_radar.sources import (
    SOURCE_REGISTRY,
    fetch_all_sources,
    fetch_all_sources_with_metrics,
    register_source,
)
from research_radar.sources.base import SourcePlugin


def _now_rfc2822() -> str:
    return datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rss_xml(title: str, link: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f"<item><title>{title}</title><link>{link}</link>"
        f"<description>Summary for {title}</description>"
        f"<pubDate>{_now_rfc2822()}</pubDate></item></channel></rss>"
    )


def _arxiv_atom(aid: str, title: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        f"<entry><id>https://arxiv.org/abs/{aid}</id>"
        f"<title>{title}</title><summary>Abstract</summary>"
        f"<published>{_now_iso()}</published></entry></feed>"
    )


# ---------------------------------------------------------------------------
# 1. Multi-host parallel execution
# ---------------------------------------------------------------------------
def test_distinct_hosts_fetch_in_parallel_with_bounded_workers():
    barrier = threading.Barrier(4, timeout=2.0)
    active = 0
    peak_active = 0
    lock = threading.Lock()

    def slow_distinct_host_fetcher(url: str, **kwargs) -> str:
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
        try:
            # All 4 distinct hosts must reach the barrier concurrently!
            barrier.wait()
            time.sleep(0.05)
            return _rss_xml(f"Post from {url}", f"{url}/item-1")
        finally:
            with lock:
                active -= 1

    sources = [
        {"id": f"s{i}", "type": "rss", "name": f"Source {i}", "enabled": True, "url": f"https://host{i}.example.org/feed.xml"}
        for i in range(1, 5)
    ]

    t0 = time.monotonic()
    report = fetch_all_sources_with_metrics(
        sources,
        max_workers=8,
        http_fetcher=slow_distinct_host_fetcher,
    )
    elapsed = time.monotonic() - t0

    assert not report.errors
    assert len(report.items) == 4
    assert peak_active == 4
    assert elapsed < 0.8
    # Deterministic config order preserved despite concurrency
    assert [s.source_id for s in report.per_source] == ["s1", "s2", "s3", "s4"]


# ---------------------------------------------------------------------------
# 2. Single-source failure isolation (HTTP errors AND uncaught plugin crashes)
# ---------------------------------------------------------------------------
def test_single_source_failure_is_isolated():
    class _CrashingPlugin(SourcePlugin):
        source_type = "test_crash_plugin"

        def fetch(self) -> Tuple[List[NewsItem], List[str]]:
            raise ValueError("unexpected plugin crash")

    register_source("test_crash_plugin", _CrashingPlugin)
    try:
        def router(url: str, **kwargs) -> str:
            if "broken.example.org" in url:
                raise RuntimeError("curl exit 22: HTTP 503")
            return _rss_xml("Healthy Item", "https://healthy.example.org/post-1")

        items, errors = fetch_all_sources(
            [
                {"id": "ok-1", "type": "rss", "name": "Healthy", "enabled": True, "url": "https://healthy.example.org/rss"},
                {"id": "bad-http", "type": "rss", "name": "Broken RSS", "enabled": True, "url": "https://broken.example.org/rss"},
                {"id": "bad-crash", "type": "test_crash_plugin", "name": "Crasher", "enabled": True},
            ],
            max_workers=6,
            http_fetcher=router,
        )
        assert len(items) == 1
        assert items[0].title == "Healthy Item"
        assert len(errors) == 2
        assert any("Broken RSS" in e and "503" in e for e in errors)
        assert any("Crasher" in e and "unexpected plugin crash" in e for e in errors)
    finally:
        SOURCE_REGISTRY.pop("test_crash_plugin", None)


# ---------------------------------------------------------------------------
# 3. ArXiv per-host serialization & interval rate limiting (cross-host parallel)
# ---------------------------------------------------------------------------
def test_arxiv_same_host_rate_limiting_and_cross_host_parallelism():
    arxiv_in_flight = 0
    arxiv_peak = 0
    arxiv_starts: List[float] = []
    other_host_during_arxiv = False
    guard = threading.Lock()

    def router(url: str, **kwargs) -> str:
        nonlocal arxiv_in_flight, arxiv_peak, other_host_during_arxiv
        if "export.arxiv.org" in url:
            with guard:
                arxiv_in_flight += 1
                arxiv_peak = max(arxiv_peak, arxiv_in_flight)
                arxiv_starts.append(time.monotonic())
            try:
                time.sleep(0.06)
                tag = "2612.90001" if "OSCE" in url else "2612.90002"
                return _arxiv_atom(tag, f"ArXiv Paper {tag}")
            finally:
                with guard:
                    arxiv_in_flight -= 1
        # Distinct host should run concurrently while ArXiv is in flight
        time.sleep(0.02)
        with guard:
            if arxiv_in_flight > 0:
                other_host_during_arxiv = True
        return _rss_xml("Fast Blog", "https://fastblog.example.org/1")

    limiter = HostRateLimiter(arxiv_min_interval=0.12)
    items, errors = fetch_all_sources(
        [
            {"id": "arxiv-q1", "type": "arxiv", "name": "ArXiv Q1", "enabled": True, "categories": [], "query": 'all:"OSCE"'},
            {"id": "arxiv-q2", "type": "arxiv", "name": "ArXiv Q2", "enabled": True, "categories": [], "query": 'all:"bias"'},
            {"id": "blog-1", "type": "rss", "name": "Fast Blog", "enabled": True, "url": "https://fastblog.example.org/rss"},
        ],
        max_workers=6,
        http_fetcher=router,
        rate_limiter=limiter,
    )

    assert not errors
    assert len(items) == 3
    assert arxiv_peak == 1, "export.arxiv.org queries must never overlap concurrently"
    assert len(arxiv_starts) == 2
    assert (arxiv_starts[1] - arxiv_starts[0]) >= 0.11
    assert other_host_during_arxiv, "Distinct host should run in parallel with ArXiv"


def test_host_rate_limiter_uses_injected_clock_and_sleep():
    now = [100.0]
    sleeps: List[float] = []

    def fake_clock() -> float:
        return now[0]

    def fake_sleep(dt: float) -> None:
        sleeps.append(round(dt, 4))
        now[0] += dt

    limiter = HostRateLimiter(
        host_rules={"export.arxiv.org": HostRateRule(max_concurrency=1, min_interval=1.5)},
        clock_fn=fake_clock,
        sleep_fn=fake_sleep,
    )
    wrapped = limiter.wrap(lambda url: "ok")
    assert wrapped("https://export.arxiv.org/api/query?q=1") == "ok"
    now[0] += 0.4
    assert wrapped("https://export.arxiv.org/api/query?q=2") == "ok"
    assert sleeps == [1.1]


# ---------------------------------------------------------------------------
# 4. http_get timeout, retry, non-retryable 4xx, and system proxy flags
# ---------------------------------------------------------------------------
def test_http_get_curl_flags_and_no_nested_retry_or_urllib_stall(monkeypatch):
    captured_cmds: List[Tuple[List[str], int]] = []
    urllib_called = False

    def fake_run(cmd, capture_output=True, timeout=None):
        captured_cmds.append((list(cmd), timeout))
        return subprocess.CompletedProcess(
            cmd,
            returncode=22,
            stdout=b"",
            stderr=b"curl: (22) The requested URL returned error: 503",
        )

    def fail_urllib(*args, **kwargs):
        nonlocal urllib_called
        urllib_called = True
        raise AssertionError("urllib fallback must not run after curl HTTP error")

    monkeypatch.setattr(http_client, "_has_curl", lambda: True)
    monkeypatch.setattr(http_client, "_resolve_system_proxy", lambda url: None)
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(http_client.urllib.request, "urlopen", fail_urllib)

    with pytest.raises(RuntimeError, match="curl exit 22"):
        http_get("https://example.org/broken.rss", timeout=10, retries=2, connect_timeout=5)

    # Single curl invocation — NO outer Python retry loop multiplying curl retries
    assert len(captured_cmds) == 1
    assert not urllib_called
    cmd, sub_timeout = captured_cmds[0]
    assert "--connect-timeout" in cmd and cmd[cmd.index("--connect-timeout") + 1] == "5"
    assert "-m" in cmd and cmd[cmd.index("-m") + 1] == "10"
    assert "--retry" in cmd and cmd[cmd.index("--retry") + 1] == "1"
    assert "--retry-delay" in cmd and cmd[cmd.index("--retry-delay") + 1] == "1"
    assert "--retry-max-time" in cmd and cmd[cmd.index("--retry-max-time") + 1] == "15"
    assert "--retry-all-errors" not in cmd
    assert sub_timeout == 18


def test_http_get_curl_system_proxy_and_stale_proxy_direct_fallback(monkeypatch):
    cmds: List[List[str]] = []

    def fake_run(cmd, capture_output=True, timeout=None):
        cmds.append(list(cmd))
        if "-x" in cmd:
            # Simulate stale proxy refusing connection (curl exit 7)
            return subprocess.CompletedProcess(cmd, returncode=7, stdout=b"", stderr=b"Failed to connect to proxy")
        return subprocess.CompletedProcess(cmd, returncode=0, stdout=b"<rss/>", stderr=b"")

    monkeypatch.setattr(http_client, "_has_curl", lambda: True)
    monkeypatch.setattr(http_client, "_resolve_system_proxy", lambda url: "http://127.0.0.1:7890")
    monkeypatch.setattr(subprocess, "run", fake_run)

    body = http_get("https://example.org/feed.xml", timeout=10, retries=2)
    assert body == "<rss/>"
    assert len(cmds) == 2
    assert "-x" in cmds[0] and "http://127.0.0.1:7890" in cmds[0]
    assert "-x" not in cmds[1]


def test_http_get_urllib_fast_fails_on_404_and_retries_503(monkeypatch):
    calls: List[str] = []

    def fake_urlopen_404(req, timeout=None):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", hdrs=None, fp=None)

    monkeypatch.setattr(http_client.urllib.request, "urlopen", fake_urlopen_404)
    monkeypatch.setattr(http_client.time, "sleep", lambda s: None)

    with pytest.raises(urllib.error.HTTPError):
        http_get("https://example.org/missing", timeout=10, retries=3, use_curl=False)
    assert len(calls) == 1, "HTTP 404 must fail immediately without retries"

    # Now verify 503 retries once when retries=2
    calls_503: List[str] = []

    def fake_urlopen_503(req, timeout=None):
        calls_503.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", hdrs=None, fp=None)

    monkeypatch.setattr(http_client.urllib.request, "urlopen", fake_urlopen_503)
    with pytest.raises(urllib.error.HTTPError):
        http_get("https://example.org/down", timeout=10, retries=2, use_curl=False)
    assert len(calls_503) == 2


# ---------------------------------------------------------------------------
# 5. Config fetch validation & CLI output keyword compatibility
# ---------------------------------------------------------------------------
def test_config_fetch_validation_and_cli_output_compat(tmp_path: Path, monkeypatch, capsys):
    vault = tmp_path / "Vault"
    vault.mkdir()
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault))

    cfg = default_config_dict()
    assert cfg["fetch"]["max_workers"] == 8
    assert cfg["fetch"]["connect_timeout"] == 5
    assert cfg["fetch"]["timeout"] == 10

    cfg["app"]["data_dir"] = str(tmp_path / "data")
    cfg["llm"]["enabled"] = False
    cfg["obsidian"] = {
        "enabled": True,
        "vault_path": "${OBSIDIAN_VAULT_PATH}",
        "root_folder": "Research Radar",
        "write_mode": "daily_only",
    }
    cfg["sources"] = [
        {"id": "ok", "type": "rss", "name": "OK Feed", "enabled": True, "url": "https://example.org/ok.xml"}
    ]
    cfg_path = tmp_path / "config.yaml"
    save_config(cfg, cfg_path)

    loaded = load_config(cfg_path)
    errs, _ = loaded.validate()
    assert errs == []

    # Invalid fetch values produce validation errors
    cfg_bad = default_config_dict()
    cfg_bad["fetch"]["max_workers"] = 0
    cfg_bad["fetch"]["arxiv_min_interval"] = -1
    bad_path = tmp_path / "bad.yaml"
    save_config(cfg_bad, bad_path)
    bad_errs, _ = load_config(bad_path).validate()
    assert any("fetch.max_workers" in e for e in bad_errs)
    assert any("fetch.arxiv_min_interval" in e for e in bad_errs)

    # CLI run preserves required stdout keywords (Digest, Saved digest, Obsidian)
    monkeypatch.setattr(
        "research_radar.sources.http_get",
        lambda url, **kw: _rss_xml("CLI Compat Paper", "https://example.org/p1"),
    )
    rc = cli_main(["run", "--config", str(cfg_path), "--skip-notify", "--date", "2026-12-27"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Digest 2026-12-27" in out
    assert "Fetch:" in out
    assert "Saved digest:" in out
    assert "Obsidian:" in out
