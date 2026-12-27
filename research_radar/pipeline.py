"""End-to-end pipeline orchestrating fetch, filter, summarize, Obsidian Wiki, and notifications."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from research_radar.config import AppConfig
from research_radar.filter import deduplicate_items, filter_and_rank
from research_radar.llm import LLMClient, summarize_rule_based, summarize_with_llm
from research_radar.models import Digest, NewsItem
from research_radar.notifiers import NotifyResult, dispatch_notifications
from research_radar.notifiers.base import PostJsonFn
from research_radar.obsidian import ObsidianWikiWriter, ObsidianWriteReport
from research_radar.scheduler.daemon import resolve_tz
from research_radar.sources import (
    DEFAULT_FETCH_MAX_WORKERS,
    FetchBatchReport,
    fetch_all_sources_with_metrics,
)
from research_radar.sources.base import FetchFn
from research_radar.state import StateStore


@dataclass
class PipelineRunReport:
    digest: Digest
    digest_path: Optional[Path] = None
    obsidian_report: Optional[ObsidianWriteReport] = None
    notify_results: List[NotifyResult] = field(default_factory=list)
    fetch_errors: List[str] = field(default_factory=list)
    fetch_elapsed_seconds: Optional[float] = None
    dry_run: bool = False


class RadarPipeline:
    """Orchestrates fetch -> dedup/filter -> summarize -> Obsidian -> notify."""

    def __init__(
        self,
        config: AppConfig,
        state: Optional[StateStore] = None,
        http_fetcher: Optional[FetchFn] = None,
        post_fn: Optional[PostJsonFn] = None,
    ) -> None:
        self.config = config
        self.state = state or StateStore(
            data_dir=config.data_dir,
            dedup_days=int(config.app.get("dedup_days", 30)),
        )
        self.http_fetcher = http_fetcher
        self.post_fn = post_fn
        self.last_fetch_report: Optional[FetchBatchReport] = None

    def today_str(self) -> str:
        tz = resolve_tz(str(self.config.app.get("timezone") or "Asia/Shanghai"))
        return datetime.now(tz).strftime("%Y-%m-%d")

    def fetch(
        self,
        save_cache: bool = True,
        include_seen: bool = False,
    ) -> Tuple[List[NewsItem], List[str]]:
        fetch_cfg = self.config.fetch
        fetch_report = fetch_all_sources_with_metrics(
            self.config.sources,
            window_days=int(self.config.app.get("window_days", 7)),
            recent_hours=int(self.config.app.get("recent_hours", 48)),
            max_workers=int(fetch_cfg.get("max_workers", DEFAULT_FETCH_MAX_WORKERS)),
            http_fetcher=self.http_fetcher,
            fetch_config=fetch_cfg,
        )
        self.last_fetch_report = fetch_report
        raw_items, errors = fetch_report.items, fetch_report.errors
        deduped = deduplicate_items(
            raw_items,
            state=self.state,
            skip_pushed=not include_seen,
        )
        ranked = filter_and_rank(deduped, self.config.topics)

        if save_cache:
            self.state.mark_seen(ranked)
            self.state.save_fetched_cache(ranked, errors=errors)
            self.state.record_run("fetch")
            self.state.save()

        return ranked, errors

    def summarize(
        self,
        items: List[NewsItem],
        date_str: Optional[str] = None,
        force_rule_fallback: bool = False,
        errors: Optional[List[str]] = None,
    ) -> Digest:
        dstr = date_str or self.today_str()
        app_name = str(self.config.app.get("name") or "AI 热点日报")
        language = str(self.config.app.get("language") or "zh-CN")
        llm_cfg = self.config.llm
        highlights_count = int(llm_cfg.get("highlights_count", 3))
        items_per_section = int(llm_cfg.get("items_per_section", 4))

        if force_rule_fallback or not llm_cfg.get("enabled", True):
            return summarize_rule_based(
                items=items,
                date_str=dstr,
                app_name=app_name,
                language=language,
                topics=self.config.topics,
                highlights_count=highlights_count,
                items_per_section=items_per_section,
                errors=errors,
            )

        client = LLMClient(llm_cfg, post_fn=self.post_fn)
        return summarize_with_llm(
            items=items,
            client=client,
            date_str=dstr,
            app_name=app_name,
            language=language,
            topics=self.config.topics,
            highlights_count=highlights_count,
            items_per_section=items_per_section,
            custom_prompt=str(llm_cfg.get("custom_prompt") or ""),
            errors=errors,
        )

    def write_obsidian(self, digest: Digest, dry_run: bool = False) -> ObsidianWriteReport:
        writer = ObsidianWikiWriter(self.config.obsidian, state=self.state)
        return writer.write_digest(digest, dry_run=dry_run)

    def notify(self, digest: Digest, dry_run: bool = False) -> List[NotifyResult]:
        return dispatch_notifications(
            self.config.notifiers,
            digest=digest,
            dry_run=dry_run,
            post_fn=self.post_fn,
        )

    def run(
        self,
        dry_run: bool = False,
        from_cache: bool = False,
        skip_llm: bool = False,
        skip_obsidian: bool = False,
        skip_notify: bool = False,
        include_seen: bool = False,
        date_str: Optional[str] = None,
    ) -> PipelineRunReport:
        fetch_elapsed: Optional[float] = None
        if from_cache:
            cached = self.state.load_fetched_cache()
            items = cached["items"]
            fetch_errors = cached["errors"]
        else:
            items, fetch_errors = self.fetch(
                save_cache=not dry_run,
                include_seen=include_seen,
            )
            if self.last_fetch_report is not None:
                fetch_elapsed = self.last_fetch_report.elapsed_seconds

        digest = self.summarize(
            items=items,
            date_str=date_str,
            force_rule_fallback=skip_llm,
            errors=fetch_errors,
        )

        digest_path: Optional[Path] = None
        if not dry_run:
            digest_path = self.state.save_digest(digest)

        obs_report: Optional[ObsidianWriteReport] = None
        if not skip_obsidian and self.config.obsidian.get("enabled", False):
            obs_report = self.write_obsidian(digest, dry_run=dry_run)

        notify_results: List[NotifyResult] = []
        if not skip_notify:
            notify_results = self.notify(digest, dry_run=dry_run)

        if not dry_run:
            any_enabled = any(n.get("enabled", False) for n in self.config.notifiers)
            any_ok = any(r.ok for r in notify_results)
            if (not any_enabled) or any_ok or skip_notify:
                self.state.mark_pushed([item.canonical_id for item in digest.all_items()])
            self.state.record_run("run")
            self.state.save()

        return PipelineRunReport(
            digest=digest,
            digest_path=digest_path,
            obsidian_report=obs_report,
            notify_results=notify_results,
            fetch_errors=fetch_errors,
            fetch_elapsed_seconds=fetch_elapsed,
            dry_run=dry_run,
        )

    def send_latest(
        self,
        dry_run: bool = False,
        skip_llm: bool = False,
        skip_obsidian: bool = False,
    ) -> PipelineRunReport:
        """Used in split schedule mode: summarize latest fetched cache (or reuse latest digest) & send."""
        cached = self.state.load_fetched_cache()
        if cached["items"]:
            return self.run(
                dry_run=dry_run,
                from_cache=True,
                skip_llm=skip_llm,
                skip_obsidian=skip_obsidian,
                skip_notify=False,
            )

        digest = self.state.load_latest_digest()
        if digest is None:
            raise RuntimeError(
                "No cached fetch or saved digest found. Run `research-radar fetch` or `research-radar run` first."
            )

        obs_report = None
        if not skip_obsidian and self.config.obsidian.get("enabled", False):
            obs_report = self.write_obsidian(digest, dry_run=dry_run)

        notify_results = self.notify(digest, dry_run=dry_run)
        if not dry_run:
            if any(r.ok for r in notify_results):
                self.state.mark_pushed([item.canonical_id for item in digest.all_items()])
            self.state.record_run("send")
            self.state.save()

        return PipelineRunReport(
            digest=digest,
            obsidian_report=obs_report,
            notify_results=notify_results,
            dry_run=dry_run,
        )
