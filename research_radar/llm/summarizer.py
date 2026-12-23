"""Digest summarization (LLM-powered with deterministic rule-based fallback) and Markdown rendering."""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from typing import Any, Dict, List, Optional

from research_radar.llm.client import LLMClient
from research_radar.models import Digest, DigestHighlight, DigestItem, NewsItem

JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def _extract_json_object(text: str) -> Dict[str, Any]:
    text = text.strip()
    m = JSON_FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    return json.loads(text)


def _group_items(
    items: List[NewsItem],
    topics: List[Dict[str, Any]],
    items_per_section: int = 4,
) -> "OrderedDict[str, List[NewsItem]]":
    grouped: "OrderedDict[str, List[NewsItem]]" = OrderedDict()
    use_topics = bool(topics)
    for item in items:
        if use_topics and item.topics:
            sec = item.topics[0]
        else:
            sec = item.source_name or item.category or "General"
        bucket = grouped.setdefault(sec, [])
        if len(bucket) < items_per_section:
            bucket.append(item)
    return grouped


def render_digest_markdown(digest: Digest) -> str:
    """Render Digest into crisp Markdown compatible with Feishu post, WeCom, Obsidian, etc."""
    is_zh = digest.language.lower().startswith("zh")
    lines: List[str] = [f"🌐 {digest.app_name} · {digest.date}", ""]

    if digest.highlights:
        hdr = f"🔥 今日要点({len(digest.highlights)} 条)" if is_zh else f"🔥 Top Highlights ({len(digest.highlights)})"
        lines.append(hdr)
        lines.append("")
        for idx, h in enumerate(digest.highlights, 1):
            lines.append(f"{idx}. **{h.title}** — {h.summary}")
        lines.append("")

    for sec_name, sec_items in digest.sections.items():
        if not sec_items:
            continue
        icon = "📚" if "arxiv" in sec_name.lower() else "📰"
        lines.append(f"{icon} **{sec_name}**")
        for item in sec_items:
            desc = item.summary.strip()
            if desc:
                lines.append(f"- [{item.title}]({item.link}) — {desc}")
            else:
                lines.append(f"- [{item.title}]({item.link})")
        lines.append("")

    if digest.conclusion:
        lines.append("💡 一句话总结" if is_zh else "💡 Bottom Line")
        lines.append(digest.conclusion.strip())
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def summarize_rule_based(
    items: List[NewsItem],
    date_str: str,
    app_name: str,
    language: str = "zh-CN",
    topics: Optional[List[Dict[str, Any]]] = None,
    highlights_count: int = 3,
    items_per_section: int = 4,
    raw_items_count: Optional[int] = None,
    errors: Optional[List[str]] = None,
) -> Digest:
    """Deterministic local summarizer when LLM is disabled or unavailable."""
    grouped = _group_items(items, topics or [], items_per_section=items_per_section)
    sections: Dict[str, List[DigestItem]] = OrderedDict()
    flat_items: List[DigestItem] = []

    for sec_name, sec_news in grouped.items():
        d_items: List[DigestItem] = []
        for ni in sec_news:
            snippet = (ni.summary or "").strip()
            if len(snippet) > 180:
                snippet = snippet[:177].rstrip() + "..."
            di = DigestItem(
                title=ni.title,
                link=ni.link,
                summary=snippet,
                source_name=ni.source_name,
                category=ni.category,
                takeaway=snippet,
                topics=list(ni.topics) if ni.topics else [sec_name],
                tags=list(ni.tags),
                concepts=[],
                canonical_id=ni.canonical_id,
                published=ni.published,
            )
            d_items.append(di)
            flat_items.append(di)
        sections[sec_name] = d_items

    highlights = [
        DigestHighlight(
            title=di.title,
            summary=di.summary or di.source_name,
            links=[di.link],
        )
        for di in flat_items[:highlights_count]
    ]

    is_zh = language.lower().startswith("zh")
    conclusion = (
        f"共整理 {len(flat_items)} 条精选资讯（来自 {len(sections)} 个分组）。"
        if is_zh
        else f"Curated {len(flat_items)} items across {len(sections)} sections."
    )

    digest = Digest(
        date=date_str,
        app_name=app_name,
        language=language,
        highlights=highlights,
        sections=sections,
        conclusion=conclusion,
        raw_items_count=raw_items_count if raw_items_count is not None else len(items),
        selected_items_count=len(flat_items),
        generated_by="rule_fallback",
        errors=list(errors or []),
    )
    digest.markdown = render_digest_markdown(digest)
    return digest


def summarize_with_llm(
    items: List[NewsItem],
    client: LLMClient,
    date_str: str,
    app_name: str,
    language: str = "zh-CN",
    topics: Optional[List[Dict[str, Any]]] = None,
    highlights_count: int = 3,
    items_per_section: int = 4,
    custom_prompt: str = "",
    raw_items_count: Optional[int] = None,
    errors: Optional[List[str]] = None,
) -> Digest:
    """Summarize curated items via LLM; gracefully falls back to rule-based on failure."""
    if not items:
        return summarize_rule_based(
            items=[],
            date_str=date_str,
            app_name=app_name,
            language=language,
            topics=topics,
            highlights_count=highlights_count,
            items_per_section=items_per_section,
            raw_items_count=raw_items_count,
            errors=errors,
        )

    if not client.enabled:
        return summarize_rule_based(
            items=items,
            date_str=date_str,
            app_name=app_name,
            language=language,
            topics=topics,
            highlights_count=highlights_count,
            items_per_section=items_per_section,
            raw_items_count=raw_items_count,
            errors=errors,
        )

    grouped = _group_items(items, topics or [], items_per_section=items_per_section * 2)
    candidate_map: Dict[str, NewsItem] = {}
    compact_candidates: List[Dict[str, Any]] = []
    for sec_name, sec_news in grouped.items():
        for ni in sec_news:
            if ni.canonical_id in candidate_map:
                continue
            candidate_map[ni.canonical_id] = ni
            compact_candidates.append(
                {
                    "canonical_id": ni.canonical_id,
                    "section": sec_name,
                    "title": ni.title,
                    "link": ni.link,
                    "source": ni.source_name,
                    "topics": ni.topics,
                    "summary": (ni.summary or "")[:360],
                }
            )

    lang_desc = "简体中文" if language.lower().startswith("zh") else "English"
    system_prompt = (
        f"You are an expert research analyst writing a crisp daily briefing in {lang_desc}. "
        "Be factual, concrete (cite numbers/methods from the provided abstracts), never invent claims or URLs, "
        "and output ONLY a valid JSON object matching the requested schema."
    )
    if custom_prompt:
        system_prompt += f"\nAdditional user instructions: {custom_prompt}"

    user_prompt = (
        f"Date: {date_str}\n"
        f"Briefing title: {app_name}\n"
        f"Select up to {items_per_section} strongest items per section, generate {highlights_count} top highlights, "
        f"and extract 2-4 concise concept keywords per item (for Obsidian wiki links).\n\n"
        "Return strict JSON with this exact schema:\n"
        "{\n"
        '  "highlights": [{"title": "...", "summary": "...", "links": ["..."]}],\n'
        '  "items": [\n'
        '    {"canonical_id": "...", "section": "...", "summary": "1-2 sentence sharp summary", '
        '"takeaway": "why it matters", "concepts": ["Concept A", "Concept B"]}\n'
        "  ],\n"
        '  "conclusion": "One-sentence overarching takeaway of today."\n'
        "}\n\n"
        f"Candidates:\n{json.dumps(compact_candidates, ensure_ascii=False)}"
    )

    try:
        raw_reply = client.complete(system_prompt, user_prompt)
        parsed = _extract_json_object(raw_reply)
    except Exception as exc:
        fb_errors = list(errors or []) + [f"LLM fallback triggered: {exc}"]
        return summarize_rule_based(
            items=items,
            date_str=date_str,
            app_name=app_name,
            language=language,
            topics=topics,
            highlights_count=highlights_count,
            items_per_section=items_per_section,
            raw_items_count=raw_items_count,
            errors=fb_errors,
        )

    sections: Dict[str, List[DigestItem]] = OrderedDict()
    selected_count = 0
    for rec in parsed.get("items") or []:
        cid = str(rec.get("canonical_id") or "").strip()
        ni = candidate_map.get(cid)
        if ni is None:
            continue
        sec_name = str(rec.get("section") or (ni.topics[0] if ni.topics else ni.source_name) or "General")
        bucket = sections.setdefault(sec_name, [])
        if len(bucket) >= items_per_section:
            continue
        concepts = [str(c).strip() for c in (rec.get("concepts") or []) if str(c).strip()][:5]
        bucket.append(
            DigestItem(
                title=ni.title,
                link=ni.link,
                summary=str(rec.get("summary") or ni.summary[:180]).strip(),
                source_name=ni.source_name,
                category=ni.category,
                takeaway=str(rec.get("takeaway") or "").strip(),
                topics=list(ni.topics) if ni.topics else [sec_name],
                tags=list(ni.tags),
                concepts=concepts,
                canonical_id=ni.canonical_id,
                published=ni.published,
            )
        )
        selected_count += 1

    if selected_count == 0:
        fb_errors = list(errors or []) + ["LLM returned 0 valid item IDs; used rule fallback."]
        return summarize_rule_based(
            items=items,
            date_str=date_str,
            app_name=app_name,
            language=language,
            topics=topics,
            highlights_count=highlights_count,
            items_per_section=items_per_section,
            raw_items_count=raw_items_count,
            errors=fb_errors,
        )

    highlights = [
        DigestHighlight(
            title=str(h.get("title") or "").strip(),
            summary=str(h.get("summary") or "").strip(),
            links=[str(u) for u in (h.get("links") or []) if str(u).strip()],
        )
        for h in (parsed.get("highlights") or [])[:highlights_count]
        if str(h.get("title") or "").strip()
    ]

    digest = Digest(
        date=date_str,
        app_name=app_name,
        language=language,
        highlights=highlights,
        sections=sections,
        conclusion=str(parsed.get("conclusion") or "").strip(),
        raw_items_count=raw_items_count if raw_items_count is not None else len(items),
        selected_items_count=selected_count,
        generated_by=f"llm:{client.provider}/{client.model}",
        errors=list(errors or []),
    )
    digest.markdown = render_digest_markdown(digest)
    return digest
