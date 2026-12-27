"""Generic RSS 2.0 and Atom 1.0 feed source plugin."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import List, Optional, Tuple

from research_radar.models import NewsItem
from research_radar.sources.base import SourcePlugin

ATOM_NS = {"a": "http://www.w3.org/2005/Atom"}
BLOCK_TAG_RE = re.compile(r"</?(?:p|div|br|li|h[1-6]|tr|td|th|blockquote)[^>]*>", re.I)
TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    unescaped = html.unescape(text or "")
    cleaned = BLOCK_TAG_RE.sub(" ", unescaped)
    cleaned = TAG_RE.sub("", cleaned)
    return " ".join(cleaned.split())


def _parse_date(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    raw = raw.strip()
    try:
        dt = parsedate_to_datetime(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


class RssSource(SourcePlugin):
    """Fetches items from any RSS 2.0 or Atom 1.0 feed."""

    source_type = "rss"

    def parse_feed(self, xml_text: str, max_items: int = 20) -> List[NewsItem]:
        root = ET.fromstring(xml_text)
        tag = root.tag.lower()
        if tag.endswith("feed"):
            return self._parse_atom(root, max_items)
        return self._parse_rss(root, max_items)

    def _parse_rss(self, root: ET.Element, max_items: int) -> List[NewsItem]:
        channel = root.find("channel")
        if channel is None:
            return []
        items: List[NewsItem] = []
        for el in channel.findall("item"):
            title = _strip_html(el.findtext("title") or "")
            link = (el.findtext("link") or "").strip()
            desc = _strip_html(el.findtext("description") or "")
            pub = _parse_date(el.findtext("pubDate"))
            if pub and pub < self.cutoff:
                continue
            if not title or not link:
                continue
            items.append(
                NewsItem(
                    title=title,
                    link=link,
                    summary=desc[:600],
                    published=pub.isoformat() if pub else "",
                    source_id=self.source_id,
                    source_name=self.source_name,
                    source_type=self.source_type,
                    category=str(self.config.get("category") or self.source_name),
                    is_recent=bool(pub and pub >= self.recent_cutoff),
                )
            )
            if len(items) >= max_items:
                break
        return items

    def _parse_atom(self, root: ET.Element, max_items: int) -> List[NewsItem]:
        items: List[NewsItem] = []
        for entry in root.findall("a:entry", ATOM_NS):
            title = _strip_html(entry.findtext("a:title", "", ATOM_NS) or "")
            link = ""
            for link_el in entry.findall("a:link", ATOM_NS):
                rel = (link_el.attrib.get("rel") or "alternate").lower()
                href = (link_el.attrib.get("href") or "").strip()
                if href and rel in ("alternate", ""):
                    link = href
                    break
            if not link:
                link = (entry.findtext("a:id", "", ATOM_NS) or "").strip()
            desc = _strip_html(
                entry.findtext("a:summary", "", ATOM_NS)
                or entry.findtext("a:content", "", ATOM_NS)
                or ""
            )
            pub = _parse_date(
                entry.findtext("a:published", "", ATOM_NS)
                or entry.findtext("a:updated", "", ATOM_NS)
            )
            if pub and pub < self.cutoff:
                continue
            if not title or not link:
                continue
            items.append(
                NewsItem(
                    title=title,
                    link=link,
                    summary=desc[:600],
                    published=pub.isoformat() if pub else "",
                    source_id=self.source_id,
                    source_name=self.source_name,
                    source_type=self.source_type,
                    category=str(self.config.get("category") or self.source_name),
                    is_recent=bool(pub and pub >= self.recent_cutoff),
                )
            )
            if len(items) >= max_items:
                break
        return items

    def fetch(self) -> Tuple[List[NewsItem], List[str]]:
        url = str(self.config.get("url") or "").strip()
        max_items = int(self.config.get("max_items", 15))
        timeout = int(self.config.get("timeout", 10))
        retries = max(1, int(self.config.get("retries", 2)))
        if not url:
            return [], [f"RSS source `{self.source_id}` missing url"]
        try:
            xml_text = self.http_fetcher(url, timeout=timeout, retries=retries)
            return self.parse_feed(xml_text, max_items=max_items), []
        except Exception as exc:
            return [], [f"RSS `{self.source_name}` ({url}): {exc}"]
