"""Generic Web page & JSON endpoint source plugin (pure stdlib HTMLParser)."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from research_radar.models import NewsItem
from research_radar.sources.base import SourcePlugin


class _AnchorExtractor(HTMLParser):
    """Minimal stdlib HTML parser extracting <a> links and their anchor text."""

    def __init__(self) -> None:
        super().__init__()
        self._in_a = False
        self._cur_href = ""
        self._cur_text: List[str] = []
        self.links: List[Tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag.lower() == "a":
            attr_map = dict(attrs)
            href = (attr_map.get("href") or "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:")):
                self._in_a = True
                self._cur_href = href
                self._cur_text = []

    def handle_data(self, data: str) -> None:
        if self._in_a:
            self._cur_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._in_a:
            text = " ".join("".join(self._cur_text).split())
            if text and self._cur_href:
                self.links.append((self._cur_href, text))
            self._in_a = False
            self._cur_href = ""
            self._cur_text = []


def _extract_by_path(data: Any, path: str) -> Any:
    if not path:
        return data
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return []
    return cur


class WebSource(SourcePlugin):
    """Scrapes links from an HTML web page or parses a JSON API endpoint."""

    source_type = "web"

    def parse_html(self, html_text: str, base_url: str, max_items: int = 15) -> List[NewsItem]:
        parser = _AnchorExtractor()
        parser.feed(html_text)

        link_pattern = str(self.config.get("link_pattern") or "").strip()
        exclude_pattern = str(self.config.get("exclude_pattern") or "").strip()
        min_title_len = int(self.config.get("min_title_len", 8))

        inc_re = re.compile(link_pattern, re.I) if link_pattern else None
        exc_re = re.compile(exclude_pattern, re.I) if exclude_pattern else None

        seen_urls = set()
        items: List[NewsItem] = []
        for raw_href, title in parser.links:
            if len(title) < min_title_len:
                continue
            full_url = urljoin(base_url, raw_href)
            if full_url in seen_urls:
                continue
            if inc_re and not inc_re.search(full_url):
                continue
            if exc_re and exc_re.search(full_url):
                continue
            seen_urls.add(full_url)
            items.append(
                NewsItem(
                    title=title,
                    link=full_url,
                    summary="",
                    published="",
                    source_id=self.source_id,
                    source_name=self.source_name,
                    source_type=self.source_type,
                    category=str(self.config.get("category") or self.source_name),
                    is_recent=True,
                )
            )
            if len(items) >= max_items:
                break
        return items

    def parse_json(self, json_text: str, base_url: str, max_items: int = 15) -> List[NewsItem]:
        data = json.loads(json_text)
        records = _extract_by_path(data, str(self.config.get("items_path") or ""))
        if not isinstance(records, list):
            return []
        title_field = str(self.config.get("title_field") or "title")
        link_field = str(self.config.get("link_field") or "url")
        summary_field = str(self.config.get("summary_field") or "summary")
        published_field = str(self.config.get("published_field") or "published_at")

        items: List[NewsItem] = []
        for rec in records[:max_items]:
            if not isinstance(rec, dict):
                continue
            title = str(rec.get(title_field) or "").strip()
            raw_link = str(rec.get(link_field) or "").strip()
            if not title or not raw_link:
                continue
            items.append(
                NewsItem(
                    title=title,
                    link=urljoin(base_url, raw_link),
                    summary=str(rec.get(summary_field) or "")[:600],
                    published=str(rec.get(published_field) or ""),
                    source_id=self.source_id,
                    source_name=self.source_name,
                    source_type=self.source_type,
                    category=str(self.config.get("category") or self.source_name),
                    is_recent=True,
                )
            )
        return items

    def fetch(self) -> Tuple[List[NewsItem], List[str]]:
        url = str(self.config.get("url") or "").strip()
        max_items = int(self.config.get("max_items", 15))
        timeout = int(self.config.get("timeout", 10))
        retries = max(1, int(self.config.get("retries", 2)))
        fmt = str(self.config.get("response_format") or "html").lower()
        if not url:
            return [], [f"Web source `{self.source_id}` missing url"]
        try:
            body = self.http_fetcher(url, timeout=timeout, retries=retries)
            if fmt == "json":
                return self.parse_json(body, base_url=url, max_items=max_items), []
            return self.parse_html(body, base_url=url, max_items=max_items), []
        except Exception as exc:
            return [], [f"Web `{self.source_name}` ({url}): {exc}"]
