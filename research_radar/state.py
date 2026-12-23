"""Persistent state for deduplication, fetch cache, and staged digests."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from research_radar.models import Digest, NewsItem


class StateStore:
    """Manages `data/state.json`, cached fetches, and saved digests."""

    def __init__(self, data_dir: Path, dedup_days: int = 30) -> None:
        self.data_dir = Path(data_dir)
        self.dedup_days = max(1, int(dedup_days))
        self.state_file = self.data_dir / "state.json"
        self.cache_file = self.data_dir / "latest_fetch.json"
        self.digests_dir = self.data_dir / "digests"
        self.latest_digest_json = self.data_dir / "latest_digest.json"
        self.latest_digest_md = self.data_dir / "latest_digest.md"
        self._state: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
        if self.state_file.exists():
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("seen", {})
                    data.setdefault("runs", {})
                    return data
            except Exception:
                pass
        return {"seen": {}, "runs": {}}

    def save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.prune()
        self.state_file.write_text(
            json.dumps(self._state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def prune(self) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.dedup_days)
        seen = self._state.get("seen", {})
        keep: Dict[str, Any] = {}
        for cid, meta in seen.items():
            ts = meta.get("last_seen") or meta.get("first_seen")
            if not ts:
                keep[cid] = meta
                continue
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt >= cutoff:
                    keep[cid] = meta
            except Exception:
                keep[cid] = meta
        self._state["seen"] = keep

    def is_pushed(self, canonical_id: str) -> bool:
        entry = self._state.get("seen", {}).get(canonical_id)
        return bool(entry and entry.get("pushed_at"))

    def is_in_obsidian(self, canonical_id: str) -> bool:
        entry = self._state.get("seen", {}).get(canonical_id)
        return bool(entry and entry.get("obsidian_note"))

    def get_obsidian_note(self, canonical_id: str) -> Optional[str]:
        entry = self._state.get("seen", {}).get(canonical_id)
        if entry:
            return entry.get("obsidian_note")
        return None

    def mark_seen(self, items: List[NewsItem]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        seen = self._state.setdefault("seen", {})
        for item in items:
            entry = seen.setdefault(
                item.canonical_id,
                {"first_seen": now, "title": item.title, "link": item.link},
            )
            entry["last_seen"] = now

    def mark_pushed(self, canonical_ids: List[str]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        seen = self._state.setdefault("seen", {})
        for cid in canonical_ids:
            entry = seen.setdefault(cid, {"first_seen": now})
            entry["last_seen"] = now
            entry["pushed_at"] = now

    def mark_obsidian(self, canonical_id: str, note_rel_path: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        seen = self._state.setdefault("seen", {})
        entry = seen.setdefault(canonical_id, {"first_seen": now})
        entry["last_seen"] = now
        entry["obsidian_note"] = note_rel_path

    def record_run(self, kind: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self._state.setdefault("runs", {})[kind] = now

    def last_run(self, kind: str) -> Optional[datetime]:
        ts = self._state.get("runs", {}).get(kind)
        if not ts:
            return None
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return None

    # --- Fetch cache (enables decoupled fetch -> send schedules) ---
    def save_fetched_cache(
        self, items: List[NewsItem], errors: Optional[List[str]] = None
    ) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "count": len(items),
            "errors": errors or [],
            "items": [item.to_dict() for item in items],
        }
        self.cache_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return self.cache_file

    def load_fetched_cache(self) -> Dict[str, Any]:
        if not self.cache_file.exists():
            return {"fetched_at": "", "items": [], "errors": []}
        data = json.loads(self.cache_file.read_text(encoding="utf-8"))
        items = [NewsItem.from_dict(x) for x in data.get("items", [])]
        return {
            "fetched_at": data.get("fetched_at", ""),
            "items": items,
            "errors": data.get("errors", []),
        }

    # --- Saved digests ---
    def save_digest(self, digest: Digest) -> Path:
        self.digests_dir.mkdir(parents=True, exist_ok=True)
        dated_md = self.digests_dir / f"digest_{digest.date}.md"
        dated_json = self.digests_dir / f"digest_{digest.date}.json"
        dated_md.write_text(digest.markdown, encoding="utf-8")
        dated_json.write_text(
            json.dumps(digest.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.latest_digest_md.write_text(digest.markdown, encoding="utf-8")
        self.latest_digest_json.write_text(
            json.dumps(digest.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return dated_md

    def load_latest_digest(self) -> Optional[Digest]:
        if not self.latest_digest_json.exists():
            return None
        data = json.loads(self.latest_digest_json.read_text(encoding="utf-8"))
        return Digest.from_dict(data)
