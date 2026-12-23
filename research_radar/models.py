"""Core data models for Research Radar."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

ARXIV_ID_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5})(?:v\d+)?", re.I)
ARXIV_OLD_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([a-z-]+/[0-9]{7})(?:v\d+)?", re.I)
DOI_RE = re.compile(r"doi\.org/(10\.\d{4,9}/[^\s?#]+)", re.I)
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ref", "source", "fbclid", "gclid", "mc_cid", "mc_eid",
}


def normalize_url(url: str) -> str:
    """Normalize URL by stripping fragments, tracking query params, and arXiv version suffixes."""
    if not url:
        return ""
    url = url.strip()
    m = ARXIV_ID_RE.search(url)
    if m:
        return f"https://arxiv.org/abs/{m.group(1)}"
    m_old = ARXIV_OLD_RE.search(url)
    if m_old:
        return f"https://arxiv.org/abs/{m_old.group(1)}"
    parsed = urlparse(url)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    query = urlencode(sorted(query_pairs))
    return urlunparse((scheme, netloc, path, "", query, ""))


def compute_canonical_id(link: str = "", title: str = "") -> str:
    """Compute a stable canonical identifier for deduplication across runs and Obsidian."""
    norm = normalize_url(link)
    m = ARXIV_ID_RE.search(norm)
    if m:
        return f"arxiv:{m.group(1)}"
    m_old = ARXIV_OLD_RE.search(norm)
    if m_old:
        return f"arxiv:{m_old.group(1)}"
    m_doi = DOI_RE.search(norm)
    if m_doi:
        return f"doi:{m_doi.group(1).lower()}"
    seed = norm or re.sub(r"\s+", " ", (title or "").strip().lower())
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]
    return f"url:{digest}"


@dataclass
class NewsItem:
    title: str
    link: str
    summary: str = ""
    published: str = ""
    source_id: str = ""
    source_name: str = ""
    source_type: str = ""
    category: str = ""
    announce_type: str = ""
    is_recent: bool = False
    canonical_id: str = ""
    authors: List[str] = field(default_factory=list)
    topics: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    score: float = 0.0
    extra: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.link = normalize_url(self.link) if self.link else ""
        if not self.canonical_id:
            self.canonical_id = compute_canonical_id(self.link, self.title)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NewsItem":
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in allowed}
        return cls(**filtered)


@dataclass
class DigestHighlight:
    title: str
    summary: str
    links: List[str] = field(default_factory=list)


@dataclass
class DigestItem:
    title: str
    link: str
    summary: str
    source_name: str = ""
    category: str = ""
    takeaway: str = ""
    topics: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    concepts: List[str] = field(default_factory=list)
    canonical_id: str = ""
    published: str = ""

    def __post_init__(self) -> None:
        if not self.canonical_id:
            self.canonical_id = compute_canonical_id(self.link, self.title)


@dataclass
class Digest:
    date: str
    app_name: str
    language: str = "zh-CN"
    highlights: List[DigestHighlight] = field(default_factory=list)
    sections: Dict[str, List[DigestItem]] = field(default_factory=dict)
    conclusion: str = ""
    markdown: str = ""
    raw_items_count: int = 0
    selected_items_count: int = 0
    generated_by: str = "rule_fallback"
    errors: List[str] = field(default_factory=list)

    def all_items(self) -> List[DigestItem]:
        result: List[DigestItem] = []
        for items in self.sections.values():
            result.extend(items)
        return result

    def to_dict(self) -> Dict[str, Any]:
        return {
            "date": self.date,
            "app_name": self.app_name,
            "language": self.language,
            "highlights": [asdict(h) for h in self.highlights],
            "sections": {
                sec: [asdict(item) for item in items]
                for sec, items in self.sections.items()
            },
            "conclusion": self.conclusion,
            "markdown": self.markdown,
            "raw_items_count": self.raw_items_count,
            "selected_items_count": self.selected_items_count,
            "generated_by": self.generated_by,
            "errors": list(self.errors),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Digest":
        highlights = [
            DigestHighlight(**h) for h in data.get("highlights", [])
        ]
        sections = {
            sec: [DigestItem(**item) for item in items]
            for sec, items in data.get("sections", {}).items()
        }
        return cls(
            date=data.get("date", ""),
            app_name=data.get("app_name", "Research Radar"),
            language=data.get("language", "zh-CN"),
            highlights=highlights,
            sections=sections,
            conclusion=data.get("conclusion", ""),
            markdown=data.get("markdown", ""),
            raw_items_count=int(data.get("raw_items_count", 0)),
            selected_items_count=int(data.get("selected_items_count", 0)),
            generated_by=data.get("generated_by", "unknown"),
            errors=list(data.get("errors", [])),
        )
