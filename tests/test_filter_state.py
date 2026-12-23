"""Tests for deduplication, topic keyword filtering, and StateStore."""

from __future__ import annotations

from pathlib import Path

from research_radar.filter import deduplicate_items, filter_and_rank
from research_radar.models import NewsItem
from research_radar.state import StateStore


def test_dedup_and_state_persistence(tmp_path: Path):
    state = StateStore(tmp_path / "data", dedup_days=30)
    a1 = NewsItem(title="Paper A", link="https://arxiv.org/abs/2612.00001v1", summary="short")
    a2 = NewsItem(title="Paper A", link="https://arxiv.org/abs/2612.00001v2", summary="much longer abstract", announce_type="new")
    b1 = NewsItem(title="Paper B", link="https://arxiv.org/abs/2612.00002", summary="other")

    deduped = deduplicate_items([a1, a2, b1], state=state, skip_pushed=True)
    assert len(deduped) == 2
    assert deduped[0].summary == "much longer abstract"
    assert deduped[0].announce_type == "new"

    # Mark Paper A pushed and reload StateStore
    state.mark_pushed([a1.canonical_id])
    state.save()

    state2 = StateStore(tmp_path / "data", dedup_days=30)
    deduped2 = deduplicate_items([a1, b1], state=state2, skip_pushed=True)
    assert [i.title for i in deduped2] == ["Paper B"]


def test_topic_filtering_and_excludes():
    items = [
        NewsItem(title="Multi-Agent Tool Use Planning", link="https://example.com/1", summary="RL agent benchmark", is_recent=True),
        NewsItem(title="A Survey of Agent Systems", link="https://example.com/2", summary="comprehensive survey only"),
        NewsItem(title="Unrelated Cooking Recipe", link="https://example.com/3", summary="pasta and sauce"),
    ]
    topics = [
        {
            "id": "agents",
            "name": "AI Agents",
            "keywords": ["agent", "planning"],
            "exclude_keywords": ["survey"],
            "max_items": 5,
            "tags": ["ai/agents"],
        }
    ]
    ranked = filter_and_rank(items, topics)
    assert len(ranked) == 1
    assert ranked[0].title == "Multi-Agent Tool Use Planning"
    assert ranked[0].topics == ["AI Agents"]
    assert "ai/agents" in ranked[0].tags
