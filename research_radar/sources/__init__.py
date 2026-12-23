"""Source plugin registry and concurrent fetch runner."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple, Type

from research_radar.models import NewsItem
from research_radar.sources.arxiv import ArxivSource
from research_radar.sources.base import FetchFn, SourcePlugin
from research_radar.sources.rss import RssSource
from research_radar.sources.web import WebSource

SOURCE_REGISTRY: Dict[str, Type[SourcePlugin]] = {
    "arxiv": ArxivSource,
    "rss": RssSource,
    "web": WebSource,
}


def register_source(source_type: str, plugin_cls: Type[SourcePlugin]) -> None:
    """Register a custom SourcePlugin class at runtime."""
    SOURCE_REGISTRY[source_type] = plugin_cls


def create_source(
    cfg: Dict[str, Any],
    window_days: int = 7,
    recent_hours: int = 48,
    http_fetcher: Optional[FetchFn] = None,
) -> SourcePlugin:
    stype = str(cfg.get("type") or "").strip().lower()
    cls = SOURCE_REGISTRY.get(stype)
    if cls is None:
        raise ValueError(
            f"Unknown source type `{stype}`. Available: {', '.join(sorted(SOURCE_REGISTRY))}"
        )
    return cls(
        cfg,
        window_days=window_days,
        recent_hours=recent_hours,
        http_fetcher=http_fetcher,
    )


def fetch_all_sources(
    source_configs: List[Dict[str, Any]],
    window_days: int = 7,
    recent_hours: int = 48,
    max_workers: int = 4,
    http_fetcher: Optional[FetchFn] = None,
) -> Tuple[List[NewsItem], List[str]]:
    """Concurrently fetch all enabled sources."""
    enabled = [cfg for cfg in source_configs if cfg.get("enabled", True)]
    if not enabled:
        return [], ["No enabled sources configured."]

    plugins: List[SourcePlugin] = []
    errors: List[str] = []
    for cfg in enabled:
        try:
            plugins.append(
                create_source(
                    cfg,
                    window_days=window_days,
                    recent_hours=recent_hours,
                    http_fetcher=http_fetcher,
                )
            )
        except Exception as exc:
            errors.append(str(exc))

    all_items: List[NewsItem] = []
    workers = max(1, min(max_workers, len(plugins))) if plugins else 1
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(p.fetch) for p in plugins]
        for fut in futs:
            items, errs = fut.result()
            all_items.extend(items)
            errors.extend(errs)

    return all_items, errors
