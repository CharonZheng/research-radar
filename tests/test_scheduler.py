"""Tests for cross-platform schedule generators and built-in RadarDaemon."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from research_radar.config import default_config_dict, load_config, save_config
from research_radar.scheduler import (
    RadarDaemon,
    render_cron_entries,
    render_launchd_plists,
    render_windows_powershell,
)


def _make_config(tmp_path: Path, mode: str = "split"):
    cfg = default_config_dict()
    cfg["schedule"] = {
        "mode": mode,
        "fetch": {"times": ["08:30"], "interval_minutes": 360},
        "send": {"times": ["09:00", "20:00"]},
        "backend": "auto",
    }
    p = tmp_path / "config.yaml"
    save_config(cfg, p)
    return load_config(p)


def test_platform_schedule_generators(tmp_path: Path):
    cfg = _make_config(tmp_path, mode="split")

    plists = render_launchd_plists(cfg, python_bin="/usr/bin/python3")
    assert "com.research-radar.fetch" in plists
    assert "com.research-radar.send" in plists
    assert "<key>StartInterval</key>\n    <integer>21600</integer>" in plists["com.research-radar.fetch"]
    assert "<key>Hour</key><integer>9</integer>" in plists["com.research-radar.send"]

    cron = render_cron_entries(cfg, python_bin="/usr/bin/python3")
    assert "30 8 * * *" in cron
    assert "0 */6 * * *" in cron
    assert "0 9 * * *" in cron
    assert "0 20 * * *" in cron

    ps1 = render_windows_powershell(cfg, python_bin="C:\\Python\\python.exe")
    assert "ResearchRadar-Fetch" in ps1
    assert "ResearchRadar-Send" in ps1
    assert '-Daily -At "09:00"' in ps1


def test_daemon_tick_split_and_dedup(tmp_path: Path):
    cfg = _make_config(tmp_path, mode="split")
    events = []
    daemon = RadarDaemon(
        cfg,
        on_fetch=lambda: events.append("fetch"),
        on_send=lambda: events.append("send"),
        on_run=lambda: events.append("run"),
    )

    tz_sh = timezone(timedelta(hours=8))
    t_fetch = datetime(2026, 12, 23, 8, 30, tzinfo=tz_sh)
    daemon.tick(t_fetch)
    # Ticking again in the same minute must NOT double-fire
    daemon.tick(t_fetch + timedelta(seconds=20))
    assert events.count("fetch") == 1

    # Send at 09:00
    t_send = datetime(2026, 12, 23, 9, 0, tzinfo=tz_sh)
    daemon.tick(t_send)
    assert "send" in events

    # Interval fetch after 6 hours (14:30)
    t_interval = datetime(2026, 12, 23, 14, 30, tzinfo=tz_sh)
    daemon.tick(t_interval)
    assert events.count("fetch") == 2
