"""Source plugin registry and concurrent fetch runner with per-host rate limiting."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Type

from research_radar.http_client import (
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_RETRY_DELAY,
    HostRateLimiter,
    http_get,
)
from research_radar.models import NewsItem
from research_radar.sources.arxiv import ArxivSource
from research_radar.sources.base import FetchFn, SourcePlugin
from research_radar.sources.rss import RssSource
from research_radar.sources.web import WebSource

DEFAULT_FETCH_MAX_WORKERS = 8

SOURCE_REGISTRY: Dict[str, Type[SourcePlugin]] = {
    "arxiv": ArxivSource,
    "rss": RssSource,
    "web": WebSource,
}


@dataclass
class SourceFetchStat:
    """Timing and outcome telemetry for a single source plugin."""

    source_id: str
    source_name: str
    source_type: str
    items_count: int = 0
    errors: List[str] = field(default_factory=list)
    elapsed_seconds: float = 0.0


@dataclass
class FetchBatchReport:
    """Aggregated result and timing metrics for a multi-source fetch batch."""

    items: List[NewsItem] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    elapsed_seconds: float = 0.0
    per_source: List[SourceFetchStat] = field(default_factory=list)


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


def _apply_fetch_defaults(
    cfg: Dict[str, Any], fetch_config: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    if not fetch_config:
        return cfg
    merged = dict(cfg)
    if "timeout" not in merged and fetch_config.get("timeout") is not None:
        merged["timeout"] = int(fetch_config["timeout"])
    if "retries" not in merged and fetch_config.get("retries") is not None:
        merged["retries"] = int(fetch_config["retries"])
    return merged


def _build_batch_fetcher(
    http_fetcher: Optional[FetchFn],
    fetch_config: Optional[Dict[str, Any]],
    rate_limiter: Optional[HostRateLimiter],
) -> FetchFn:
    if http_fetcher is None:
        conn_timeout = int(
            (fetch_config or {}).get("connect_timeout", DEFAULT_CONNECT_TIMEOUT)
        )
        retry_delay = float(
            (fetch_config or {}).get("retry_delay", DEFAULT_RETRY_DELAY)
        )

        def base_fetcher(url: str, **kwargs: Any) -> str:
            kwargs.setdefault("connect_timeout", conn_timeout)
            kwargs.setdefault("retry_delay", retry_delay)
            return http_get(url, **kwargs)
    else:
        base_fetcher = http_fetcher

    if rate_limiter is not None:
        return rate_limiter.wrap(base_fetcher)
    return base_fetcher


def fetch_all_sources_with_metrics(
    source_configs: List[Dict[str, Any]],
    window_days: int = 7,
    recent_hours: int = 48,
    max_workers: Optional[int] = None,
    http_fetcher: Optional[FetchFn] = None,
    fetch_config: Optional[Dict[str, Any]] = None,
    rate_limiter: Optional[HostRateLimiter] = None,
) -> FetchBatchReport:
    """Concurrently fetch all enabled sources with per-host rate limiting and isolation."""
    t_batch = time.monotonic()
    enabled = [cfg for cfg in source_configs if cfg.get("enabled", True)]
    if not enabled:
        return FetchBatchReport(
            items=[],
            errors=["No enabled sources configured."],
            elapsed_seconds=round(time.monotonic() - t_batch, 3),
            per_source=[],
        )

    fcfg = fetch_config or {}
    if max_workers is None:
        resolved_workers = int(fcfg.get("max_workers", DEFAULT_FETCH_MAX_WORKERS))
    else:
        resolved_workers = int(max_workers)

    limiter = rate_limiter
    if limiter is None:
        arxiv_interval = fcfg.get("arxiv_min_interval")
        limiter = HostRateLimiter(
            arxiv_min_interval=float(arxiv_interval) if arxiv_interval is not None else None
        )

    shared_fetcher = _build_batch_fetcher(http_fetcher, fcfg, limiter)

    plugins: List[SourcePlugin] = []
    errors: List[str] = []
    for cfg in enabled:
        try:
            plugins.append(
                create_source(
                    _apply_fetch_defaults(cfg, fcfg),
                    window_days=window_days,
                    recent_hours=recent_hours,
                    http_fetcher=shared_fetcher,
                )
            )
        except Exception as exc:
            errors.append(str(exc))

    def _run_plugin(plugin: SourcePlugin) -> Tuple[List[NewsItem], SourceFetchStat]:
        t0 = time.monotonic()
        try:
            items, errs = plugin.fetch()
        except Exception as exc:
            items, errs = [], [f"Source `{plugin.source_name}` ({plugin.source_id}): {exc}"]
        elapsed = round(time.monotonic() - t0, 3)
        stat = SourceFetchStat(
            source_id=plugin.source_id,
            source_name=plugin.source_name,
            source_type=plugin.source_type,
            items_count=len(items),
            errors=list(errs),
            elapsed_seconds=elapsed,
        )
        return items, stat

    all_items: List[NewsItem] = []
    per_source: List[SourceFetchStat] = []
    workers = max(1, min(resolved_workers, len(plugins))) if plugins else 1
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_run_plugin, p) for p in plugins]
        for fut in futs:
            items, stat = fut.result()
            all_items.extend(items)
            errors.extend(stat.errors)
            per_source.append(stat)

    return FetchBatchReport(
        items=all_items,
        errors=errors,
        elapsed_seconds=round(time.monotonic() - t_batch, 3),
        per_source=per_source,
    )


def fetch_all_sources(
    source_configs: List[Dict[str, Any]],
    window_days: int = 7,
    recent_hours: int = 48,
    max_workers: int = DEFAULT_FETCH_MAX_WORKERS,
    http_fetcher: Optional[FetchFn] = None,
    fetch_config: Optional[Dict[str, Any]] = None,
    rate_limiter: Optional[HostRateLimiter] = None,
) -> Tuple[List[NewsItem], List[str]]:
    """Concurrently fetch all enabled sources (backward-compatible tuple return)."""
    report = fetch_all_sources_with_metrics(
        source_configs,
        window_days=window_days,
        recent_hours=recent_hours,
        max_workers=max_workers,
        http_fetcher=http_fetcher,
        fetch_config=fetch_config,
        rate_limiter=rate_limiter,
    )
    return report.items, report.errors
