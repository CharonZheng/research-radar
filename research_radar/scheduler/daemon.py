"""Built-in lightweight cross-platform scheduler daemon (pure stdlib)."""

from __future__ import annotations

import signal
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Set

from research_radar.config import AppConfig

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore


def resolve_tz(tz_name: str):
    if ZoneInfo is not None and tz_name:
        try:
            return ZoneInfo(tz_name)
        except Exception:
            pass
    return datetime.now().astimezone().tzinfo or timezone.utc


class RadarDaemon:
    """In-process scheduler respecting daily times and interval_minutes."""

    def __init__(
        self,
        config: AppConfig,
        on_fetch: Callable[[], None],
        on_send: Callable[[], None],
        on_run: Callable[[], None],
        poll_seconds: int = 20,
        refresh_config: Optional[Callable[[], Optional[AppConfig]]] = None,
    ) -> None:
        self.config = config
        self.on_fetch = on_fetch
        self.on_send = on_send
        self.on_run = on_run
        self.poll_seconds = max(1, int(poll_seconds))
        self.refresh_config = refresh_config
        self.tz = resolve_tz(str(config.app.get("timezone") or "Asia/Shanghai"))
        self._fired_slots: Set[str] = set()
        self._last_interval_run: Dict[str, datetime] = {}
        self._stop = False

    def stop(self, *_args) -> None:
        self._stop = True

    def tick(self, now: Optional[datetime] = None) -> List[str]:
        """Evaluate schedules at `now` and invoke matching callbacks. Returns triggered job names."""
        if self.refresh_config:
            updated = self.refresh_config()
            if updated is not None:
                self.config = updated
                self.tz = resolve_tz(str(updated.app.get("timezone") or "Asia/Shanghai"))
        current = now.astimezone(self.tz) if now else datetime.now(self.tz)
        hhmm = current.strftime("%H:%M")
        day_key = current.strftime("%Y-%m-%d")

        sched = self.config.schedule
        mode = str(sched.get("mode") or "combined").lower()
        fetch_cfg = sched.get("fetch") or {}
        send_cfg = sched.get("send") or {}

        fetch_times = [str(t) for t in (fetch_cfg.get("times") or [])]
        send_times = [str(t) for t in (send_cfg.get("times") or ["09:00"])]
        interval = fetch_cfg.get("interval_minutes")
        interval_mins = int(interval) if interval is not None else None

        triggered: List[str] = []

        if mode == "split":
            if hhmm in fetch_times:
                slot = f"fetch:{day_key}:{hhmm}"
                if slot not in self._fired_slots:
                    self._fired_slots.add(slot)
                    self._last_interval_run["fetch"] = current
                    self.on_fetch()
                    triggered.append("fetch")

            if interval_mins:
                last = self._last_interval_run.get("fetch")
                if last is None or (current - last) >= timedelta(minutes=interval_mins):
                    self._last_interval_run["fetch"] = current
                    self.on_fetch()
                    triggered.append("fetch_interval")

            if hhmm in send_times:
                slot = f"send:{day_key}:{hhmm}"
                if slot not in self._fired_slots:
                    self._fired_slots.add(slot)
                    self.on_send()
                    triggered.append("send")
        else:
            if hhmm in send_times:
                slot = f"run:{day_key}:{hhmm}"
                if slot not in self._fired_slots:
                    self._fired_slots.add(slot)
                    self._last_interval_run["run"] = current
                    self.on_run()
                    triggered.append("run")

            if interval_mins:
                last = self._last_interval_run.get("run")
                if last is None or (current - last) >= timedelta(minutes=interval_mins):
                    self._last_interval_run["run"] = current
                    self.on_run()
                    triggered.append("run_interval")

        # Keep _fired_slots bounded to today's entries
        if len(self._fired_slots) > 100:
            self._fired_slots = {s for s in self._fired_slots if day_key in s}

        return triggered

    def run_forever(self) -> None:
        signal.signal(signal.SIGINT, self.stop)
        signal.signal(signal.SIGTERM, self.stop)
        while not self._stop:
            self.tick()
            for _ in range(self.poll_seconds):
                if self._stop:
                    break
                time.sleep(1)
