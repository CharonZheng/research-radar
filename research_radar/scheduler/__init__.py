"""Scheduler package exports."""

from __future__ import annotations

from research_radar.scheduler.daemon import RadarDaemon, resolve_tz
from research_radar.scheduler.generators import (
    build_jobs,
    detect_backend,
    install_schedule,
    render_cron_entries,
    render_launchd_plists,
    render_schedule,
    render_windows_powershell,
    uninstall_schedule,
)

__all__ = [
    "RadarDaemon",
    "resolve_tz",
    "build_jobs",
    "detect_backend",
    "install_schedule",
    "render_cron_entries",
    "render_launchd_plists",
    "render_schedule",
    "render_windows_powershell",
    "uninstall_schedule",
]
