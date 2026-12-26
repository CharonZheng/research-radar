"""Obsidian LLM Wiki writer: frontmatter, topic hubs, daily notes, item notes, wikilinks, dedup."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from research_radar.config import normalize_obsidian_root_folder, resolve_obsidian_target
from research_radar.models import Digest, DigestItem
from research_radar.state import StateStore

INVALID_FILENAME_RE = re.compile(r'[\\/:*?"<>|\r\n]+')
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)

ITEMS_START = "<!-- radar:items:start -->"
ITEMS_END = "<!-- radar:items:end -->"
INDEX_START = "<!-- radar:index:start -->"
INDEX_END = "<!-- radar:index:end -->"


def sanitize_filename(name: str, max_len: int = 80) -> str:
    """Convert an arbitrary title into a clean cross-platform Obsidian note filename."""
    cleaned = INVALID_FILENAME_RE.sub(" ", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-")
    if not cleaned:
        cleaned = "untitled"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" ._-")
    return cleaned


def _yaml_frontmatter(data: Dict[str, Any]) -> str:
    dumped = yaml.safe_dump(
        data,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    return f"---\n{dumped}\n---\n"


def _parse_frontmatter(text: str) -> Dict[str, Any]:
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}
    try:
        parsed = yaml.safe_load(m.group(1))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _replace_managed_block(
    existing_text: str, start_marker: str, end_marker: str, new_block: str
) -> str:
    """Replace content between markers while preserving user-written notes outside them."""
    wrapped = f"{start_marker}\n{new_block.rstrip()}\n{end_marker}"
    if start_marker in existing_text and end_marker in existing_text:
        pattern = re.compile(
            re.escape(start_marker) + r".*?" + re.escape(end_marker),
            re.S,
        )
        return pattern.sub(lambda _: wrapped, existing_text, count=1)
    sep = "\n\n" if existing_text.strip() else ""
    return existing_text.rstrip() + sep + wrapped + "\n"


@dataclass
class ObsidianWriteReport:
    created: List[str] = field(default_factory=list)
    updated: List[str] = field(default_factory=list)
    skipped_duplicates: List[str] = field(default_factory=list)
    dry_run: bool = False


class ObsidianWikiWriter:
    """Writes curated digests into a local Obsidian vault using LLM Wiki conventions."""

    def __init__(
        self,
        obsidian_config: Dict[str, Any],
        state: Optional[StateStore] = None,
    ) -> None:
        self.config = obsidian_config
        self.enabled = bool(obsidian_config.get("enabled", False))
        raw_vault = str(obsidian_config.get("vault_path") or "").strip()
        self.vault_path: Optional[Path] = (
            Path(raw_vault).expanduser().resolve() if raw_vault else None
        )
        raw_root = obsidian_config.get("root_folder")
        self._root_folder_error: Optional[str] = None
        try:
            self.root_folder = normalize_obsidian_root_folder(
                "Research Radar" if raw_root is None else raw_root
            )
        except ValueError as exc:
            self.root_folder = ""
            self._root_folder_error = str(exc)
        self.write_mode = str(obsidian_config.get("write_mode") or "full_wiki")
        self.dedup_by = str(obsidian_config.get("dedup_by") or "canonical_id")
        self.update_index = bool(obsidian_config.get("update_index", True))
        self.default_tags = [str(t) for t in (obsidian_config.get("default_tags") or ["research-radar"])]
        self.state = state

    @property
    def root_dir(self) -> Path:
        if not self.vault_path:
            raise ValueError("obsidian.vault_path is not configured.")
        if self._root_folder_error:
            raise ValueError(self._root_folder_error)
        return resolve_obsidian_target(self.vault_path, self.root_folder)

    def _join_rel(self, *parts: str) -> str:
        rel = "/".join(p.strip("/") for p in parts if p)
        return f"{self.root_folder}/{rel}" if self.root_folder else rel

    def _resolve_note_path(self, rel_path: str) -> Path:
        if not self.vault_path:
            raise ValueError("obsidian.vault_path is not configured.")
        root = self.root_dir
        abs_path = (self.vault_path / rel_path).resolve()
        try:
            abs_path.relative_to(root)
        except ValueError:
            raise ValueError("Resolved Obsidian note path escapes target directory.") from None
        return abs_path

    def health_check(self) -> Tuple[bool, str]:
        if not self.enabled:
            return True, "Obsidian integration disabled (obsidian.enabled: false)."
        if self._root_folder_error:
            return False, self._root_folder_error
        if not self.vault_path:
            return False, "obsidian.vault_path is empty."
        if not self.vault_path.exists():
            return False, f"Obsidian vault path does not exist: {self.vault_path}"
        if not self.vault_path.is_dir():
            return False, f"Obsidian vault path is not a directory: {self.vault_path}"
        if not os.access(self.vault_path, os.W_OK):
            return False, f"Obsidian vault path is not writable: {self.vault_path}"
        try:
            self.root_dir
        except ValueError as exc:
            return False, str(exc)
        root_label = self.root_folder or "<vault root>"
        return (
            True,
            f"Vault writable: {self.vault_path} (root={root_label}, mode={self.write_mode})",
        )

    def _scan_existing_items(self) -> Tuple[Dict[str, str], Dict[str, str]]:
        """Scan Items/ folder frontmatter to build canonical_id and url dedup indexes."""
        by_cid: Dict[str, str] = {}
        by_url: Dict[str, str] = {}
        items_dir = self.root_dir / "Items"
        if not items_dir.exists():
            return by_cid, by_url
        for md_file in items_dir.glob("*.md"):
            try:
                fm = _parse_frontmatter(md_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            rel = md_file.relative_to(self.vault_path).as_posix()
            cid = str(fm.get("canonical_id") or "").strip()
            url = str(fm.get("url") or "").strip()
            if cid:
                by_cid[cid] = rel
            if url:
                by_url[url] = rel
        return by_cid, by_url

    def _wikilink(self, rel_path: str, alias: Optional[str] = None) -> str:
        target = rel_path[:-3] if rel_path.endswith(".md") else rel_path
        if alias:
            safe_alias = alias.replace("|", "-").replace("[", "(").replace("]", ")")
            return f"[[{target}|{safe_alias}]]"
        return f"[[{target}]]"

    def _item_note_rel_path(self, item: DigestItem, date_str: str) -> str:
        slug = sanitize_filename(item.title, max_len=68)
        suffix = item.canonical_id.split(":", 1)[-1][:10]
        filename = f"{date_str} - {slug} ({suffix}).md"
        return self._join_rel("Items", filename)

    def _topic_note_rel_path(self, topic_name: str) -> str:
        safe_topic = sanitize_filename(topic_name, max_len=60)
        return self._join_rel("Topics", f"{safe_topic}.md")

    def _daily_note_rel_path(self, date_str: str) -> str:
        return self._join_rel("Daily", f"{date_str}.md")

    def _index_rel_path(self) -> str:
        return self._join_rel("Index.md")

    def _render_item_note(self, item: DigestItem, date_str: str) -> str:
        tags = list(dict.fromkeys(self.default_tags + list(item.tags) + ["item"]))
        fm = _yaml_frontmatter(
            {
                "type": "research-item",
                "title": item.title,
                "canonical_id": item.canonical_id,
                "url": item.link,
                "source": item.source_name,
                "category": item.category,
                "published": item.published[:10] if item.published else "",
                "date_added": date_str,
                "topics": item.topics,
                "concepts": item.concepts,
                "tags": tags,
                "status": "unread",
            }
        )
        topic_links = " · ".join(
            self._wikilink(self._topic_note_rel_path(t), t) for t in item.topics
        )
        concept_links = " · ".join(f"[[{sanitize_filename(c, 40)}]]" for c in item.concepts)
        daily_link = self._wikilink(self._daily_note_rel_path(date_str), f"Daily {date_str}")

        body = [
            f"# {item.title}",
            "",
            f"- **Source**: {item.source_name or 'Unknown'}",
            f"- **URL**: {item.link}",
            f"- **Daily Digest**: {daily_link}",
        ]
        if topic_links:
            body.append(f"- **Topics**: {topic_links}")
        if concept_links:
            body.append(f"- **Concepts**: {concept_links}")

        body.extend(["", "## Summary", "", item.summary or "_No summary available._", ""])
        if item.takeaway and item.takeaway != item.summary:
            body.extend(["## Why It Matters", "", item.takeaway, ""])
        body.extend(["## Notes", "", "<!-- Add your personal reading notes below -->", ""])
        return fm + "\n".join(body)

    def _update_topic_page(
        self,
        topic_name: str,
        entries: List[Tuple[DigestItem, Optional[str]]],
        date_str: str,
        dry_run: bool,
        report: ObsidianWriteReport,
    ) -> None:
        rel_path = self._topic_note_rel_path(topic_name)
        abs_path = self._resolve_note_path(rel_path)
        existed = abs_path.exists()

        existing_lines: List[str] = []
        existing_text = ""
        if existed:
            existing_text = abs_path.read_text(encoding="utf-8")
            if ITEMS_START in existing_text and ITEMS_END in existing_text:
                m = re.search(
                    re.escape(ITEMS_START) + r"\n(.*?)\n" + re.escape(ITEMS_END),
                    existing_text,
                    re.S,
                )
                if m:
                    existing_lines = [ln for ln in m.group(1).splitlines() if ln.strip()]
        else:
            fm = _yaml_frontmatter(
                {
                    "type": "topic-hub",
                    "topic": topic_name,
                    "updated": date_str,
                    "tags": list(dict.fromkeys(self.default_tags + ["topic-hub"])),
                }
            )
            index_link = self._wikilink(self._index_rel_path(), "Research Radar Index")
            existing_text = (
                fm
                + f"# {topic_name}\n\n"
                + f"Back to {index_link}\n\n"
                + "## Curated Feed\n\n"
            )

        existing_blob = "\n".join(existing_lines)
        new_lines: List[str] = []
        for item, note_rel in entries:
            # Dedup inside topic hub using canonical_id comment marker or URL
            marker = f"<!-- id:{item.canonical_id} -->"
            if marker in existing_blob or (item.link and item.link in existing_blob):
                continue
            if note_rel:
                ref = self._wikilink(note_rel, item.title)
            else:
                ref = f"[{item.title}]({item.link})"
            summary_part = f" — {item.summary}" if item.summary else ""
            new_lines.append(f"- **{date_str}** · {ref}{summary_part} {marker}")

        merged_lines = new_lines + existing_lines
        block = "\n".join(merged_lines) if merged_lines else "_No entries yet._"
        updated_text = _replace_managed_block(existing_text, ITEMS_START, ITEMS_END, block)

        # Refresh `updated:` field in frontmatter if present
        updated_text = re.sub(
            r"^(updated:\s*).*$",
            f"updated: '{date_str}'",
            updated_text,
            count=1,
            flags=re.M,
        )

        if not dry_run:
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            abs_path.write_text(updated_text, encoding="utf-8")

        if existed:
            if new_lines:
                report.updated.append(rel_path)
        else:
            report.created.append(rel_path)

    def _write_daily_note(
        self,
        digest: Digest,
        item_note_map: Dict[str, str],
        dry_run: bool,
        report: ObsidianWriteReport,
    ) -> None:
        rel_path = self._daily_note_rel_path(digest.date)
        abs_path = self._resolve_note_path(rel_path)
        existed = abs_path.exists()

        topic_set = sorted(
            {t for item in digest.all_items() for t in (item.topics or [])}
        )
        fm = _yaml_frontmatter(
            {
                "type": "daily-digest",
                "title": f"{digest.app_name} {digest.date}",
                "date": digest.date,
                "topics": topic_set,
                "item_count": digest.selected_items_count,
                "generated_by": digest.generated_by,
                "tags": list(dict.fromkeys(self.default_tags + ["daily-digest"])),
            }
        )

        index_link = self._wikilink(self._index_rel_path(), "Index")
        lines = [
            f"# {digest.app_name} · {digest.date}",
            "",
            f"Navigation: {index_link}",
            "",
        ]
        if digest.highlights:
            lines.append("## Highlights")
            lines.append("")
            for idx, h in enumerate(digest.highlights, 1):
                lines.append(f"{idx}. **{h.title}** — {h.summary}")
            lines.append("")

        for sec_name, sec_items in digest.sections.items():
            if not sec_items:
                continue
            topic_link = self._wikilink(self._topic_note_rel_path(sec_name), sec_name)
            lines.append(f"## {sec_name}")
            if self.write_mode in ("full_wiki", "topic_wiki"):
                lines.append(f"Topic Hub: {topic_link}")
            lines.append("")
            for item in sec_items:
                note_rel = item_note_map.get(item.canonical_id)
                if note_rel:
                    title_ref = f"{self._wikilink(note_rel, item.title)} ([link]({item.link}))"
                else:
                    title_ref = f"[{item.title}]({item.link})"
                desc = f" — {item.summary}" if item.summary else ""
                lines.append(f"- {title_ref}{desc}")
            lines.append("")

        if digest.conclusion:
            lines.extend(["## Bottom Line", "", digest.conclusion, ""])

        content = fm + "\n".join(lines)
        if not dry_run:
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            abs_path.write_text(content, encoding="utf-8")

        (report.updated if existed else report.created).append(rel_path)

    def _update_index_page(
        self,
        digest: Digest,
        touched_topics: List[str],
        dry_run: bool,
        report: ObsidianWriteReport,
    ) -> None:
        rel_path = self._index_rel_path()
        abs_path = self._resolve_note_path(rel_path)
        existed = abs_path.exists()

        existing_topics = set(touched_topics)
        topics_dir = self.root_dir / "Topics"
        if topics_dir.exists():
            for p in topics_dir.glob("*.md"):
                existing_topics.add(p.stem)

        existing_dailies = {digest.date}
        daily_dir = self.root_dir / "Daily"
        if daily_dir.exists():
            for p in daily_dir.glob("*.md"):
                existing_dailies.add(p.stem)

        if existed:
            base_text = abs_path.read_text(encoding="utf-8")
        else:
            fm = _yaml_frontmatter(
                {
                    "type": "moc",
                    "title": f"{digest.app_name} Wiki Index",
                    "updated": digest.date,
                    "tags": list(dict.fromkeys(self.default_tags + ["moc"])),
                }
            )
            base_text = fm + f"# {digest.app_name} Wiki\n\n"

        block_lines = ["## Topic Hubs", ""]
        if existing_topics:
            for t in sorted(existing_topics):
                block_lines.append(f"- {self._wikilink(self._topic_note_rel_path(t), t)}")
        else:
            block_lines.append("_No topic pages yet._")

        block_lines.extend(["", "## Recent Daily Digests", ""])
        for d in sorted(existing_dailies, reverse=True)[:30]:
            block_lines.append(f"- {self._wikilink(self._daily_note_rel_path(d), d)}")

        updated_text = _replace_managed_block(
            base_text, INDEX_START, INDEX_END, "\n".join(block_lines)
        )
        updated_text = re.sub(
            r"^(updated:\s*).*$",
            f"updated: '{digest.date}'",
            updated_text,
            count=1,
            flags=re.M,
        )

        if not dry_run:
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            abs_path.write_text(updated_text, encoding="utf-8")

        (report.updated if existed else report.created).append(rel_path)

    def write_digest(self, digest: Digest, dry_run: bool = False) -> ObsidianWriteReport:
        """Write a Digest into Obsidian Vault following configured write_mode and dedup rules."""
        report = ObsidianWriteReport(dry_run=dry_run)
        if not self.enabled:
            return report
        if not self.vault_path:
            raise ValueError("obsidian.vault_path must be set when obsidian.enabled is true.")
        # Validate root_folder and vault containment before touching any files.
        _ = self.root_dir

        by_cid, by_url = self._scan_existing_items()
        item_note_map: Dict[str, str] = {}
        topic_entries: Dict[str, List[Tuple[DigestItem, Optional[str]]]] = {}

        for item in digest.all_items():
            existing_rel: Optional[str] = None
            if self.dedup_by == "url" and item.link in by_url:
                existing_rel = by_url[item.link]
            elif item.canonical_id in by_cid:
                existing_rel = by_cid[item.canonical_id]
            elif self.state and self.state.get_obsidian_note(item.canonical_id):
                cand = self.state.get_obsidian_note(item.canonical_id)
                if cand and (self.vault_path / cand).exists():
                    existing_rel = cand

            note_rel: Optional[str] = None
            if self.write_mode == "full_wiki":
                if existing_rel:
                    note_rel = existing_rel
                    report.skipped_duplicates.append(existing_rel)
                else:
                    note_rel = self._item_note_rel_path(item, digest.date)
                    abs_item_path = self._resolve_note_path(note_rel)
                    note_content = self._render_item_note(item, digest.date)
                    if not dry_run:
                        abs_item_path.parent.mkdir(parents=True, exist_ok=True)
                        abs_item_path.write_text(note_content, encoding="utf-8")
                        if self.state:
                            self.state.mark_obsidian(item.canonical_id, note_rel)
                    report.created.append(note_rel)
                    by_cid[item.canonical_id] = note_rel
                    if item.link:
                        by_url[item.link] = note_rel
                item_note_map[item.canonical_id] = note_rel

            for topic in item.topics or [item.source_name or "General"]:
                topic_entries.setdefault(topic, []).append((item, note_rel))

        # Write Topic Hub pages
        if self.write_mode in ("full_wiki", "topic_wiki"):
            for topic_name, entries in topic_entries.items():
                self._update_topic_page(topic_name, entries, digest.date, dry_run, report)

        # Write Daily Digest page
        self._write_daily_note(digest, item_note_map, dry_run, report)

        # Update Index MOC
        if self.update_index and self.write_mode in ("full_wiki", "topic_wiki"):
            self._update_index_page(
                digest, list(topic_entries.keys()), dry_run, report
            )

        return report
