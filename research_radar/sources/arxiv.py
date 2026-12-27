"""ArXiv source plugin with 4-stage fallback chain (RSS -> donor RSS -> Atom API -> HTML list)."""

from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional, Tuple

from research_radar.models import NewsItem
from research_radar.sources.base import SourcePlugin

ATOM_NS = {"a": "http://www.w3.org/2005/Atom"}
ARXIV_API = "https://export.arxiv.org/api/query"
ARXIV_RSS = "https://rss.arxiv.org/rss/{}"
ARXIV_LIST = "https://arxiv.org/list/{}/new"


def _parse_pub_date(raw: Optional[str]) -> Optional[datetime]:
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


def _announce_type(desc: str) -> str:
    m = re.search(r"Announce Type:\s*(\w+)", desc or "")
    return m.group(1) if m else ""


def _clean_abstract(desc: str) -> str:
    """Strip 'arXiv:... Announce Type: ... Abstract:' prefix from RSS descriptions."""
    text = re.sub(r"^arXiv:\S+\s+Announce Type:\s*\w+\s*", "", desc or "", flags=re.I)
    text = re.sub(r"^Abstract:\s*", "", text.strip(), flags=re.I)
    return " ".join(text.split())


def _primary_cat(item_el: ET.Element) -> str:
    cats = item_el.findall("category")
    if cats:
        return (cats[0].text or "").strip()
    return ""


class ArxivSource(SourcePlugin):
    """Fetches freshly announced ArXiv papers by category and/or custom search query."""

    source_type = "arxiv"

    def _make_item(
        self,
        title: str,
        link: str,
        summary: str,
        pub: Optional[datetime],
        cat: str,
        announce_type: str = "",
        authors: Optional[List[str]] = None,
    ) -> NewsItem:
        clean_link = re.sub(r"v\d+$", "", link.strip())
        return NewsItem(
            title=" ".join(title.split()),
            link=clean_link,
            summary=_clean_abstract(summary)[:600],
            published=pub.isoformat() if pub else "",
            source_id=self.source_id,
            source_name=f"{self.source_name} {cat}".strip() if cat else self.source_name,
            source_type=self.source_type,
            category=cat,
            announce_type=announce_type,
            is_recent=bool(pub and pub >= self.recent_cutoff),
            authors=authors or [],
        )

    def _parse_rss(self, xml_text: str, cat: str, limit: int = 400) -> List[NewsItem]:
        root = ET.fromstring(xml_text)
        channel = root.find("channel")
        if channel is None:
            return []
        items: List[NewsItem] = []
        for el in channel.findall("item")[:limit]:
            title = (el.findtext("title") or "").strip()
            link = (el.findtext("link") or "").strip()
            desc = (el.findtext("description") or "").strip()
            pub = _parse_pub_date(el.findtext("pubDate"))
            if pub and pub < self.cutoff:
                continue
            if not title or not link:
                continue
            items.append(
                self._make_item(
                    title=title,
                    link=link,
                    summary=desc,
                    pub=pub,
                    cat=cat,
                    announce_type=_announce_type(desc),
                )
            )
        return items

    def _parse_rss_buckets(self, xml_text: str) -> Dict[str, List[NewsItem]]:
        buckets: Dict[str, List[NewsItem]] = {}
        root = ET.fromstring(xml_text)
        channel = root.find("channel")
        if channel is None:
            return buckets
        for el in channel.findall("item"):
            title = (el.findtext("title") or "").strip()
            link = (el.findtext("link") or "").strip()
            desc = (el.findtext("description") or "").strip()
            pub = _parse_pub_date(el.findtext("pubDate"))
            if pub and pub < self.cutoff:
                continue
            pcat = _primary_cat(el)
            if not pcat or not title or not link:
                continue
            buckets.setdefault(pcat, []).append(
                self._make_item(
                    title=title,
                    link=link,
                    summary=desc,
                    pub=pub,
                    cat=pcat,
                    announce_type=_announce_type(desc),
                )
            )
        return buckets

    def _parse_atom(self, xml_text: str, cat: str, limit: int = 100) -> List[NewsItem]:
        root = ET.fromstring(xml_text)
        items: List[NewsItem] = []
        for e in root.findall("a:entry", ATOM_NS)[:limit]:
            title = " ".join((e.findtext("a:title", "", ATOM_NS) or "").split())
            link = (e.findtext("a:id", "", ATOM_NS) or "").replace("http://", "https://")
            desc = " ".join((e.findtext("a:summary", "", ATOM_NS) or "").split())
            pub = _parse_pub_date(e.findtext("a:published", "", ATOM_NS))
            authors = [
                (a.findtext("a:name", "", ATOM_NS) or "").strip()
                for a in e.findall("a:author", ATOM_NS)
                if (a.findtext("a:name", "", ATOM_NS) or "").strip()
            ]
            if pub and pub < self.cutoff:
                continue
            if not title or not link:
                continue
            items.append(
                self._make_item(
                    title=title,
                    link=link,
                    summary=desc,
                    pub=pub,
                    cat=cat,
                    authors=authors[:5],
                )
            )
        return items

    def _parse_listing(self, html_text: str, cat: str, limit: int = 60) -> List[NewsItem]:
        items: List[NewsItem] = []
        blocks = re.split(r"<dt>", html_text)[1:]
        for b in blocks[:limit]:
            m = re.search(r"(?:arxiv\.org)?/abs/([0-9]{4}\.[0-9]{4,5})", b)
            t = re.search(
                r'<div class="list-title[^"]*">.*?<span class="descriptor">[^<]*</span>\s*([^<]+)',
                b,
                re.S,
            )
            if not m:
                continue
            aid = m.group(1)
            title = " ".join((t.group(1) if t else "").split())
            if not title:
                continue
            items.append(
                self._make_item(
                    title=title,
                    link=f"https://arxiv.org/abs/{aid}",
                    summary="",
                    pub=None,
                    cat=cat,
                )
            )
        return items

    def _fetch_category(
        self,
        cat: str,
        donors: List[str],
        max_items: int,
        prefer_new: bool,
        rss_cache: Optional[Dict[str, Tuple[Optional[str], Optional[str]]]] = None,
    ) -> Tuple[List[NewsItem], Optional[str]]:
        errors: List[str] = []
        cache = rss_cache if rss_cache is not None else {}
        rss_timeout = int(self.config.get("rss_timeout", self.config.get("timeout", 12)))
        api_timeout = int(self.config.get("api_timeout", self.config.get("timeout", 15)))
        retries = max(1, int(self.config.get("retries", 2)))

        def _get_rss(target_cat: str, timeout: int) -> str:
            if target_cat in cache:
                cached_xml, cached_err = cache[target_cat]
                if cached_xml is None:
                    raise RuntimeError(cached_err or "cached rss failure")
                return cached_xml
            try:
                xml_data = self.http_fetcher(ARXIV_RSS.format(target_cat), timeout=timeout, retries=1)
                cache[target_cat] = (xml_data, None)
                return xml_data
            except Exception as exc:
                cache[target_cat] = (None, str(exc))
                raise

        # Stage 1: Direct RSS
        try:
            xml = _get_rss(cat, timeout=rss_timeout)
            items = self._parse_rss(xml, cat=cat, limit=400)
            if items:
                return self._trim(items, max_items, prefer_new), None
            errors.append("rss empty")
        except Exception as exc:
            errors.append(f"rss: {exc}")

        # Stage 2: Donor RSS primary-category split (weekend/holiday resilience)
        for donor in donors:
            if donor == cat:
                continue
            try:
                xml = _get_rss(donor, timeout=rss_timeout)
                buckets = self._parse_rss_buckets(xml)
                items = buckets.get(cat) or []
                if items:
                    return self._trim(items, max_items, prefer_new), None
            except Exception as exc:
                errors.append(f"donor {donor}: {exc}")

        # Stage 3: Atom API
        try:
            q = urllib.parse.urlencode(
                {
                    "search_query": f"cat:{cat}",
                    "sortBy": "submittedDate",
                    "sortOrder": "descending",
                    "max_results": min(100, max(max_items * 3, 40)),
                }
            )
            xml = self.http_fetcher(f"{ARXIV_API}?{q}", timeout=api_timeout, retries=retries)
            items = self._parse_atom(xml, cat=cat, limit=100)
            if items:
                return self._trim(items, max_items, prefer_new), None
            errors.append("atom api empty")
        except Exception as exc:
            errors.append(f"atom api: {exc}")

        # Stage 4: HTML /list/<cat>/new fallback
        try:
            html = self.http_fetcher(ARXIV_LIST.format(cat), timeout=rss_timeout, retries=1)
            items = self._parse_listing(html, cat=cat, limit=max(max_items * 2, 30))
            if items:
                return self._trim(items, max_items, prefer_new), None
            errors.append("html list empty")
        except Exception as exc:
            errors.append(f"html list: {exc}")

        return [], f"ArXiv {cat}: {'; '.join(errors)}"

    @staticmethod
    def _trim(items: List[NewsItem], max_items: int, prefer_new: bool) -> List[NewsItem]:
        if prefer_new:
            items = sorted(
                items,
                key=lambda i: (
                    1 if i.is_recent else 0,
                    1 if i.announce_type == "new" else 0,
                ),
                reverse=True,
            )
        return items[:max_items]

    def fetch(self) -> Tuple[List[NewsItem], List[str]]:
        cats = [str(c).strip() for c in (self.config.get("categories") or []) if str(c).strip()]
        query = str(self.config.get("query") or "").strip()
        max_per_cat = int(self.config.get("max_items_per_cat", 12))
        prefer_new = bool(self.config.get("prefer_new", True))
        rss_timeout = int(self.config.get("rss_timeout", self.config.get("timeout", 12)))
        api_timeout = int(self.config.get("api_timeout", self.config.get("timeout", 15)))
        retries = max(1, int(self.config.get("retries", 2)))

        all_items: List[NewsItem] = []
        errors: List[str] = []
        rss_cache: Dict[str, Tuple[Optional[str], Optional[str]]] = {}

        if len(cats) > 1:
            def _prefetch_rss(target_cat: str) -> Tuple[str, Optional[str], Optional[str]]:
                try:
                    return (
                        target_cat,
                        self.http_fetcher(ARXIV_RSS.format(target_cat), timeout=rss_timeout, retries=1),
                        None,
                    )
                except Exception as exc:
                    return target_cat, None, str(exc)

            with ThreadPoolExecutor(max_workers=min(2, len(cats))) as ex:
                for target_cat, xml_data, err_msg in ex.map(_prefetch_rss, cats):
                    rss_cache[target_cat] = (xml_data, err_msg)

        for cat in cats:
            items, err = self._fetch_category(
                cat,
                donors=cats,
                max_items=max_per_cat,
                prefer_new=prefer_new,
                rss_cache=rss_cache,
            )
            all_items.extend(items)
            if err:
                errors.append(err)

        if query:
            try:
                q = urllib.parse.urlencode(
                    {
                        "search_query": query,
                        "sortBy": "submittedDate",
                        "sortOrder": "descending",
                        "max_results": max_per_cat * 2,
                    }
                )
                xml = self.http_fetcher(f"{ARXIV_API}?{q}", timeout=api_timeout, retries=retries)
                q_items = self._parse_atom(xml, cat="query", limit=max_per_cat)
                all_items.extend(q_items)
            except Exception as exc:
                errors.append(f"ArXiv query `{query}`: {exc}")

        return all_items, errors
