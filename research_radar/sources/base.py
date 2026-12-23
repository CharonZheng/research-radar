"""Base class for pluggable information source fetchers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from research_radar.http_client import http_get
from research_radar.models import NewsItem

FetchFn = Callable[..., str]


class SourcePlugin(ABC):
    """Abstract base class for a news/research source plugin."""

    source_type: str = ""

    def __init__(
        self,
        config: Dict[str, Any],
        window_days: int = 7,
        recent_hours: int = 48,
        http_fetcher: Optional[FetchFn] = None,
    ) -> None:
        self.config = config
        self.source_id = str(config.get("id") or self.source_type)
        self.source_name = str(config.get("name") or self.source_id)
        self.window_days = max(1, int(window_days))
        self.recent_hours = max(1, int(recent_hours))
        self.http_fetcher: FetchFn = http_fetcher or http_get

    @property
    def cutoff(self) -> datetime:
        return datetime.now(timezone.utc) - timedelta(days=self.window_days)

    @property
    def recent_cutoff(self) -> datetime:
        return datetime.now(timezone.utc) - timedelta(hours=self.recent_hours)

    @abstractmethod
    def fetch(self) -> Tuple[List[NewsItem], List[str]]:
        """Fetch items from this source. Returns (items, error_messages)."""
