"""Cross-platform OS scheduler generators (macOS launchd, Linux cron, Windows Task Scheduler)."""

from __future__ import annotations

import os
import platform
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from research_radar.config import AppConfig

CRON_START = "# >>> research-radar >>>"
CRON_END = "# <<< research-radar <<<"


@dataclass
class ScheduleJob:
    name: str          # "run" | "fetch" | "send"
    args: List[str]    # CLI args after `python -m research_radar`
    times: List[str]   # ["09:00", ...]
    interval_minutes: Optional[int] = None


def detect_backend(configured: str = "auto") -> str:
    if configured and configured != "auto":
        return configured.lower()
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return "launchd"
    if sys_name == "windows":
        return "windows"
    return "cron"


def build_jobs(config: AppConfig) -> List[ScheduleJob]:
    """Build logical schedule jobs from config.schedule."""
    sched = config.schedule
    mode = str(sched.get("mode") or "combined").lower()
    fetch_cfg = sched.get("fetch") or {}
    send_cfg = sched.get("send") or {}

    fetch_times = [str(t) for t in (fetch_cfg.get("times") or [])]
    fetch_interval = fetch_cfg.get("interval_minutes")
    fetch_interval_int = int(fetch_interval) if fetch_interval is not None else None
    send_times = [str(t) for t in (send_cfg.get("times") or ["09:00"])]

    cfg_arg = ["--config", str(config.config_path)]
    if mode == "split":
        jobs: List[ScheduleJob] = []
        if fetch_times or fetch_interval_int:
            jobs.append(
                ScheduleJob(
                    name="fetch",
                    args=["fetch"] + cfg_arg,
                    times=fetch_times,
                    interval_minutes=fetch_interval_int,
                )
            )
        jobs.append(
            ScheduleJob(
                name="send",
                args=["send"] + cfg_arg,
                times=send_times,
                interval_minutes=None,
            )
        )
        return jobs

    # combined mode
    return [
        ScheduleJob(
            name="run",
            args=["run"] + cfg_arg,
            times=send_times,
            interval_minutes=fetch_interval_int,
        )
    ]


def _parse_hhmm(t: str) -> Tuple[int, int]:
    h, m = t.split(":", 1)
    return int(h), int(m)


def render_launchd_plists(
    config: AppConfig,
    python_bin: Optional[str] = None,
) -> Dict[str, str]:
    """Generate macOS launchd plist XML strings keyed by label."""
    py = python_bin or sys.executable
    workdir = str(config.base_dir)
    log_dir = config.data_dir / "logs"
    plists: Dict[str, str] = {}

    for job in build_jobs(config):
        label = f"com.research-radar.{job.name}"
        prog_args = [py, "-m", "research_radar"] + job.args
        args_xml = "\n".join(f"        <string>{a}</string>" for a in prog_args)

        trigger_parts: List[str] = []
        if job.times:
            cal_entries = []
            for t in job.times:
                hour, minute = _parse_hhmm(t)
                cal_entries.append(
                    "        <dict>\n"
                    f"            <key>Hour</key><integer>{hour}</integer>\n"
                    f"            <key>Minute</key><integer>{minute}</integer>\n"
                    "        </dict>"
                )
            trigger_parts.append(
                "    <key>StartCalendarInterval</key>\n"
                "    <array>\n"
                + "\n".join(cal_entries)
                + "\n    </array>"
            )
        if job.interval_minutes:
            trigger_parts.append(
                "    <key>StartInterval</key>\n"
                f"    <integer>{int(job.interval_minutes) * 60}</integer>"
            )

        plist = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n'
            "<dict>\n"
            f"    <key>Label</key>\n    <string>{label}</string>\n"
            "    <key>ProgramArguments</key>\n"
            "    <array>\n"
            f"{args_xml}\n"
            "    </array>\n"
            f"    <key>WorkingDirectory</key>\n    <string>{workdir}</string>\n"
            + "\n".join(trigger_parts)
            + "\n"
            f"    <key>StandardOutPath</key>\n    <string>{log_dir / (job.name + '.out.log')}</string>\n"
            f"    <key>StandardErrorPath</key>\n    <string>{log_dir / (job.name + '.err.log')}</string>\n"
            "    <key>RunAtLoad</key>\n    <false/>\n"
            "</dict>\n"
            "</plist>\n"
        )
        plists[label] = plist
    return plists


def render_cron_entries(
    config: AppConfig,
    python_bin: Optional[str] = None,
) -> str:
    """Generate Linux/Unix crontab block."""
    py = python_bin or sys.executable
    workdir = shlex.quote(str(config.base_dir))
    log_dir = config.data_dir / "logs"
    lines = [CRON_START]

    for job in build_jobs(config):
        cmd_parts = [shlex.quote(py), "-m", "research_radar"] + [shlex.quote(a) for a in job.args]
        log_file = shlex.quote(str(log_dir / f"{job.name}.log"))
        cmd = f"cd {workdir} && mkdir -p {shlex.quote(str(log_dir))} && {' '.join(cmd_parts)} >> {log_file} 2>&1"

        for t in job.times:
            hour, minute = _parse_hhmm(t)
            lines.append(f"{minute} {hour} * * * {cmd}")

        if job.interval_minutes:
            mins = int(job.interval_minutes)
            if mins < 60:
                lines.append(f"*/{mins} * * * * {cmd}")
            else:
                hours = max(1, mins // 60)
                lines.append(f"0 */{hours} * * * {cmd}")

    lines.append(CRON_END)
    return "\n".join(lines) + "\n"


def render_windows_powershell(
    config: AppConfig,
    python_bin: Optional[str] = None,
) -> str:
    """Generate Windows Task Scheduler PowerShell registration script."""
    py = python_bin or sys.executable
    workdir = str(config.base_dir)
    lines = [
        "# Research Radar — Windows Task Scheduler Setup (run in PowerShell)",
        '$ErrorActionPreference = "Stop"',
        "",
    ]
    for job in build_jobs(config):
        task_name = f"ResearchRadar-{job.name.capitalize()}"
        arg_str = " ".join(["-m", "research_radar"] + [f'"{a}"' for a in job.args])
        lines.append(f'$action = New-ScheduledTaskAction -Execute "{py}" -Argument \'{arg_str}\' -WorkingDirectory "{workdir}"')
        triggers: List[str] = []
        for idx, t in enumerate(job.times):
            tvar = f"$trigger_{job.name}_{idx}"
            lines.append(f'{tvar} = New-ScheduledTaskTrigger -Daily -At "{t}"')
            triggers.append(tvar)
        if job.interval_minutes:
            tvar = f"$trigger_{job.name}_interval"
            lines.append(
                f"{tvar} = New-ScheduledTaskTrigger -Once -At (Get-Date) "
                f"-RepetitionInterval (New-TimeSpan -Minutes {int(job.interval_minutes)})"
            )
            triggers.append(tvar)
        trigger_expr = ", ".join(triggers) if triggers else '$trigger_default'
        lines.append(
            f'Register-ScheduledTask -TaskName "{task_name}" -Action $action '
            f"-Trigger @({trigger_expr}) -Force"
        )
        lines.append("")
    return "\n".join(lines)


def render_schedule(config: AppConfig, backend: str = "auto", python_bin: Optional[str] = None) -> Tuple[str, str]:
    """Return (resolved_backend, human-readable schedule preview)."""
    resolved = detect_backend(backend or config.schedule.get("backend", "auto"))
    if resolved == "launchd":
        plists = render_launchd_plists(config, python_bin=python_bin)
        parts = [f"# --- {label}.plist ---\n{xml}" for label, xml in plists.items()]
        return resolved, "\n".join(parts)
    if resolved == "windows":
        return resolved, render_windows_powershell(config, python_bin=python_bin)
    if resolved == "daemon":
        return (
            resolved,
            f"Run built-in scheduler daemon:\n  {python_bin or sys.executable} -m research_radar daemon --config {config.config_path}\n",
        )
    return resolved, render_cron_entries(config, python_bin=python_bin)


def install_schedule(
    config: AppConfig,
    backend: str = "auto",
    dry_run: bool = False,
) -> Tuple[bool, str]:
    """Install OS schedule for launchd or cron (Windows outputs PowerShell script to run)."""
    resolved = detect_backend(backend or config.schedule.get("backend", "auto"))

    if resolved == "launchd":
        plists = render_launchd_plists(config)
        agents_dir = Path.home() / "Library" / "LaunchAgents"
        log_dir = config.data_dir / "logs"
        written: List[str] = []
        for label, xml in plists.items():
            plist_path = agents_dir / f"{label}.plist"
            written.append(str(plist_path))
            if not dry_run:
                agents_dir.mkdir(parents=True, exist_ok=True)
                log_dir.mkdir(parents=True, exist_ok=True)
                plist_path.write_text(xml, encoding="utf-8")
                subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
                res = subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True, text=True)
                if res.returncode != 0:
                    return False, f"launchctl load failed for {plist_path}: {res.stderr.strip()}"
        prefix = "[dry-run] Would install" if dry_run else "Installed"
        return True, f"{prefix} launchd plists: {', '.join(written)}"

    if resolved == "cron":
        block = render_cron_entries(config)
        if dry_run:
            return True, f"[dry-run] Would install crontab block:\n{block}"
        cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
        existing = cur.stdout if cur.returncode == 0 else ""
        cleaned = _strip_cron_block(existing)
        merged = (cleaned.rstrip() + "\n\n" + block) if cleaned.strip() else block
        proc = subprocess.run(["crontab", "-"], input=merged, text=True, capture_output=True)
        if proc.returncode != 0:
            return False, f"crontab install failed: {proc.stderr.strip()}"
        return True, "Installed crontab entries for research-radar."

    if resolved == "windows":
        script_path = config.data_dir / "install_windows_schedule.ps1"
        script = render_windows_powershell(config)
        if not dry_run:
            script_path.parent.mkdir(parents=True, exist_ok=True)
            script_path.write_text(script, encoding="utf-8")
        return True, f"Generated Windows PowerShell script: {script_path}\nRun: powershell -ExecutionPolicy Bypass -File \"{script_path}\""

    return True, f"Daemon mode selected. Run `research-radar daemon --config {config.config_path}`."


def uninstall_schedule(
    config: AppConfig,
    backend: str = "auto",
    dry_run: bool = False,
) -> Tuple[bool, str]:
    """Uninstall research-radar OS schedule entries."""
    resolved = detect_backend(backend or config.schedule.get("backend", "auto"))

    if resolved == "launchd":
        agents_dir = Path.home() / "Library" / "LaunchAgents"
        removed: List[str] = []
        for name in ("run", "fetch", "send"):
            plist_path = agents_dir / f"com.research-radar.{name}.plist"
            if plist_path.exists():
                removed.append(str(plist_path))
                if not dry_run:
                    subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
                    plist_path.unlink(missing_ok=True)
        if not removed:
            return True, "No research-radar launchd plists found."
        prefix = "[dry-run] Would remove" if dry_run else "Removed"
        return True, f"{prefix}: {', '.join(removed)}"

    if resolved == "cron":
        if dry_run:
            return True, "[dry-run] Would remove research-radar block from crontab."
        cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
        if cur.returncode != 0:
            return True, "No existing crontab."
        cleaned = _strip_cron_block(cur.stdout)
        proc = subprocess.run(["crontab", "-"], input=cleaned, text=True, capture_output=True)
        if proc.returncode != 0:
            return False, f"crontab update failed: {proc.stderr.strip()}"
        return True, "Removed research-radar entries from crontab."

    if resolved == "windows":
        return True, (
            "Run in PowerShell to uninstall:\n"
            "  Unregister-ScheduledTask -TaskName 'ResearchRadar-Run' -Confirm:$false -ErrorAction SilentlyContinue\n"
            "  Unregister-ScheduledTask -TaskName 'ResearchRadar-Fetch' -Confirm:$false -ErrorAction SilentlyContinue\n"
            "  Unregister-ScheduledTask -TaskName 'ResearchRadar-Send' -Confirm:$false -ErrorAction SilentlyContinue"
        )

    return True, "Stop the running `research-radar daemon` process."


def _strip_cron_block(text: str) -> str:
    lines = text.splitlines()
    out: List[str] = []
    inside = False
    for line in lines:
        if line.strip() == CRON_START:
            inside = True
            continue
        if line.strip() == CRON_END:
            inside = False
            continue
        if not inside:
            out.append(line)
    return "\n".join(out).strip() + ("\n" if out else "")
