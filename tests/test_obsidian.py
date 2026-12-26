"""Tests for Obsidian LLM Wiki writer: frontmatter, wikilinks, dedup, and preserving user notes."""

from __future__ import annotations

from pathlib import Path

from research_radar.llm import render_digest_markdown
from research_radar.models import Digest, DigestHighlight, DigestItem
from research_radar.obsidian import ObsidianWikiWriter
from research_radar.state import StateStore


def _make_digest(date_str: str = "2026-12-23") -> Digest:
    item = DigestItem(
        title="NG-LoRA: Natural Gradient Low-Rank Adaptation",
        link="https://arxiv.org/abs/2612.31559",
        summary="Closed-form natural gradient LoRA using K-FAC curvature.",
        source_name="ArXiv cs.LG",
        category="cs.LG",
        takeaway="Matches full LoRA with zero extra training steps.",
        topics=["LLM Systems"],
        tags=["ai/systems"],
        concepts=["LoRA", "Natural Gradient"],
        canonical_id="arxiv:2612.31559",
        published="2026-12-22T00:00:00+00:00",
    )
    d = Digest(
        date=date_str,
        app_name="AI 热点日报",
        language="zh-CN",
        highlights=[DigestHighlight(title="NG-LoRA", summary="Zero-step natural gradient LoRA.")],
        sections={"LLM Systems": [item]},
        conclusion="Efficient adaptation continues advancing.",
        raw_items_count=1,
        selected_items_count=1,
        generated_by="llm:deepseek/deepseek-chat",
    )
    d.markdown = render_digest_markdown(d)
    return d


def test_obsidian_full_wiki_write_dedup_and_preserve_user_notes(tmp_path: Path):
    vault = tmp_path / "MyVault"
    vault.mkdir()
    state = StateStore(tmp_path / "data")

    writer = ObsidianWikiWriter(
        {
            "enabled": True,
            "vault_path": str(vault),
            "root_folder": "Research Radar",
            "write_mode": "full_wiki",
            "dedup_by": "canonical_id",
            "update_index": True,
            "default_tags": ["research-radar"],
        },
        state=state,
    )
    ok, _ = writer.health_check()
    assert ok

    digest = _make_digest("2026-12-23")

    # Dry-run creates zero files
    dry_report = writer.write_digest(digest, dry_run=True)
    assert len(dry_report.created) == 4  # item + topic + daily + index
    assert not (vault / "Research Radar").exists()

    # Real write
    rep1 = writer.write_digest(digest, dry_run=False)
    assert len(rep1.created) == 4
    assert not rep1.skipped_duplicates

    topic_file = vault / "Research Radar" / "Topics" / "LLM Systems.md"
    daily_file = vault / "Research Radar" / "Daily" / "2026-12-23.md"
    index_file = vault / "Research Radar" / "Index.md"
    item_files = list((vault / "Research Radar" / "Items").glob("*.md"))

    assert topic_file.exists() and daily_file.exists() and index_file.exists()
    assert len(item_files) == 1

    item_text = item_files[0].read_text(encoding="utf-8")
    assert "canonical_id: arxiv:2612.31559" in item_text
    assert "[[Research Radar/Topics/LLM Systems|LLM Systems]]" in item_text
    assert "[[LoRA]]" in item_text
    assert "[[Research Radar/Daily/2026-12-23|Daily 2026-12-23]]" in item_text

    # Add personal user note to Topic hub outside managed block
    topic_file.write_text(
        topic_file.read_text(encoding="utf-8") + "\n## My Personal Thoughts\nKeep watching K-FAC.\n",
        encoding="utf-8",
    )

    # Re-running with same item must deduplicate (no duplicate item note, no duplicate topic bullet)
    rep2 = writer.write_digest(_make_digest("2026-12-24"), dry_run=False)
    assert len(rep2.skipped_duplicates) == 1
    assert len(list((vault / "Research Radar" / "Items").glob("*.md"))) == 1

    topic_text_after = topic_file.read_text(encoding="utf-8")
    assert "Keep watching K-FAC." in topic_text_after
    assert topic_text_after.count("<!-- id:arxiv:2612.31559 -->") == 1
    assert "2026-12-24" in index_file.read_text(encoding="utf-8")


def test_obsidian_daily_only_mode(tmp_path: Path):
    vault = tmp_path / "Vault2"
    vault.mkdir()
    writer = ObsidianWikiWriter(
        {
            "enabled": True,
            "vault_path": str(vault),
            "root_folder": "Radar",
            "write_mode": "daily_only",
        }
    )
    rep = writer.write_digest(_make_digest("2026-12-23"), dry_run=False)
    assert rep.created == ["Radar/Daily/2026-12-23.md"]
    assert not (vault / "Radar" / "Items").exists()
    assert not (vault / "Radar" / "Topics").exists()


def test_obsidian_chinese_space_paths_and_root_folder_empty(tmp_path: Path):
    vault = tmp_path / "我的 Obsidian 库"
    vault.mkdir()

    # Nested Chinese + space subfolder
    nested = ObsidianWikiWriter(
        {
            "enabled": True,
            "vault_path": str(vault),
            "root_folder": "AI 热点/每日 归档",
            "write_mode": "full_wiki",
        }
    )
    ok, msg = nested.health_check()
    assert ok and "AI 热点/每日 归档" in msg
    rep = nested.write_digest(_make_digest("2026-12-23"), dry_run=False)
    assert len(rep.created) == 4
    assert (vault / "AI 热点" / "每日 归档" / "Daily" / "2026-12-23.md").is_file()
    assert (vault / "AI 热点" / "每日 归档" / "Index.md").is_file()
    assert len(list((vault / "AI 热点" / "每日 归档" / "Items").glob("*.md"))) == 1

    # Explicit empty root_folder writes directly to vault root (not Research Radar, not /Items)
    root_writer = ObsidianWikiWriter(
        {
            "enabled": True,
            "vault_path": str(vault),
            "root_folder": "",
            "write_mode": "full_wiki",
        }
    )
    ok, msg = root_writer.health_check()
    assert ok and "<vault root>" in msg
    rep_root = root_writer.write_digest(_make_digest("2026-12-25"), dry_run=False)
    assert len(rep_root.created) == 4
    assert all(not p.startswith("/") for p in rep_root.created)
    assert (vault / "Daily" / "2026-12-25.md").is_file()
    assert (vault / "Index.md").is_file()
    assert not (vault / "Research Radar").exists()

    # Omitted root_folder keeps compatible default "Research Radar"
    default_writer = ObsidianWikiWriter(
        {
            "enabled": True,
            "vault_path": str(vault),
            "write_mode": "daily_only",
        }
    )
    assert default_writer.root_folder == "Research Radar"


def test_obsidian_rejects_traversal_and_symlink_escape(tmp_path: Path):
    import pytest

    vault = tmp_path / "vault"
    outside = tmp_path / "outside"
    vault.mkdir()
    outside.mkdir()
    escape_link = vault / "link_out"
    escape_link.symlink_to(outside)

    for bad_root in ("../outside", "/abs/path", "sub/../../outside", "a\\b", "link_out"):
        writer = ObsidianWikiWriter(
            {
                "enabled": True,
                "vault_path": str(vault),
                "root_folder": bad_root,
                "write_mode": "daily_only",
            }
        )
        ok, _ = writer.health_check()
        assert not ok
        with pytest.raises(ValueError):
            writer.write_digest(_make_digest("2026-12-26"), dry_run=False)
    assert list(outside.rglob("*.md")) == []
