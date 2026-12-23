"""Base interface for pluggable notification channels."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from research_radar.http_client import http_post_json
from research_radar.models import Digest

PostJsonFn = Callable[..., Tuple[int, str]]


@dataclass
class NotifyResult:
    notifier_id: str
    notifier_type: str
    ok: bool
    message: str
    dry_run: bool = False
    payload_preview: Optional[Any] = None


def chunk_by_utf8_bytes(text: str, max_bytes: int = 3800) -> List[str]:
    """Split markdown text on line boundaries without exceeding max_bytes in UTF-8."""
    if len(text.encode("utf-8")) <= max_bytes:
        return [text]
    chunks: List[str] = []
    cur: List[str] = []
    cur_bytes = 0
    for line in text.splitlines(keepends=True):
        lb = len(line.encode("utf-8"))
        if cur and cur_bytes + lb > max_bytes:
            chunks.append("".join(cur).strip())
            cur = [line]
            cur_bytes = lb
        else:
            cur.append(line)
            cur_bytes += lb
    if cur:
        chunks.append("".join(cur).strip())
    return [c for c in chunks if c]


class NotifierPlugin(ABC):
    """Abstract base class for a notification channel plugin."""

    notifier_type: str = ""

    def __init__(
        self,
        config: Dict[str, Any],
        post_fn: Optional[PostJsonFn] = None,
    ) -> None:
        self.config = config
        self.notifier_id = str(config.get("id") or self.notifier_type)
        self.enabled = bool(config.get("enabled", False))
        self.post_fn: PostJsonFn = post_fn or http_post_json

    @abstractmethod
    def validate_config(self) -> Tuple[bool, str]:
        """Validate required env vars / settings without sending any message."""

    @abstractmethod
    def send(self, digest: Digest, dry_run: bool = False) -> NotifyResult:
        """Send digest (or build/validate payload preview when dry_run=True)."""
