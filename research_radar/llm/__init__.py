"""LLM package exports."""

from __future__ import annotations

from research_radar.llm.client import LLMClient
from research_radar.llm.presets import LLM_PRESETS, get_preset
from research_radar.llm.summarizer import (
    render_digest_markdown,
    summarize_rule_based,
    summarize_with_llm,
)

__all__ = [
    "LLMClient",
    "LLM_PRESETS",
    "get_preset",
    "render_digest_markdown",
    "summarize_rule_based",
    "summarize_with_llm",
]
