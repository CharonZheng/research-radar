"""Deduplication, topic/keyword matching, and item ranking."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from research_radar.models import NewsItem
from research_radar.state import StateStore


def deduplicate_items(
    items: List[NewsItem],
    state: Optional[StateStore] = None,
    skip_pushed: bool = True,
) -> List[NewsItem]:
    """Deduplicate items by canonical_id within this batch and optionally against StateStore."""
    seen: Dict[str, NewsItem] = {}
    ordered: List[NewsItem] = []
    for item in items:
        if skip_pushed and state and state.is_pushed(item.canonical_id):
            continue
        existing = seen.get(item.canonical_id)
        if existing is None:
            seen[item.canonical_id] = item
            ordered.append(item)
        else:
            # Prefer item with richer summary or primary "new" announcement
            if len(item.summary) > len(existing.summary):
                existing.summary = item.summary
            if item.announce_type == "new" and existing.announce_type != "new":
                existing.announce_type = "new"
            if item.is_recent:
                existing.is_recent = True
    return ordered


def _keyword_matches(text: str, keyword: str) -> bool:
    kw = keyword.strip().lower()
    if not kw:
        return False
    return kw in text


def filter_and_rank(
    items: List[NewsItem],
    topics: List[Dict[str, Any]],
    keep_unmatched: bool = False,
) -> List[NewsItem]:
    """Score and filter items according to user-defined topics and keywords.

    If `topics` is empty, all items are retained and sorted by recency & primary announcement.
    """
    if not topics:
        for item in items:
            score = 0.0
            if item.is_recent:
                score += 2.0
            if item.announce_type == "new":
                score += 1.0
            item.score = score
        return sorted(items, key=lambda x: x.score, reverse=True)

    topic_buckets: Dict[str, List[NewsItem]] = {
        str(t.get("name") or t.get("id")): [] for t in topics
    }
    unmatched: List[NewsItem] = []

    for item in items:
        title_l = (item.title or "").lower()
        summary_l = (item.summary or "").lower()
        combined = f"{title_l}\n{summary_l}"

        matched_topics: List[str] = []
        matched_tags: List[str] = []
        best_score = 0.0

        for topic in topics:
            tname = str(topic.get("name") or topic.get("id") or "General")
            keywords = [str(k) for k in (topic.get("keywords") or []) if str(k).strip()]
            excludes = [str(k) for k in (topic.get("exclude_keywords") or []) if str(k).strip()]

            if any(_keyword_matches(combined, ex) for ex in excludes):
                continue

            if not keywords:
                # Topic with no keywords acts as catch-all
                t_score = 1.0
            else:
                t_score = 0.0
                for kw in keywords:
                    if _keyword_matches(title_l, kw):
                        t_score += 3.0
                    elif _keyword_matches(summary_l, kw):
                        t_score += 1.5

            if t_score > 0:
                matched_topics.append(tname)
                for tag in topic.get("tags") or []:
                    if str(tag) not in matched_tags:
                        matched_tags.append(str(tag))
                best_score = max(best_score, t_score)

        if matched_topics:
            item.topics = matched_topics
            item.tags = list(dict.fromkeys(item.tags + matched_tags))
            item.score = best_score + (2.0 if item.is_recent else 0.0) + (
                1.0 if item.announce_type == "new" else 0.0
            )
            primary_topic = matched_topics[0]
            topic_buckets.setdefault(primary_topic, []).append(item)
        else:
            item.score = (1.0 if item.is_recent else 0.0)
            unmatched.append(item)

    selected: List[NewsItem] = []
    seen_ids = set()
    for topic in topics:
        tname = str(topic.get("name") or topic.get("id") or "General")
        cap = int(topic.get("max_items", 8))
        bucket = sorted(topic_buckets.get(tname, []), key=lambda x: x.score, reverse=True)
        for item in bucket[:cap]:
            if item.canonical_id not in seen_ids:
                seen_ids.add(item.canonical_id)
                selected.append(item)

    if keep_unmatched:
        for item in sorted(unmatched, key=lambda x: x.score, reverse=True):
            if item.canonical_id not in seen_ids:
                seen_ids.add(item.canonical_id)
                selected.append(item)

    return selected
