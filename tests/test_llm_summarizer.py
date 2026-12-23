"""Tests for LLMClient (OpenAI-compat, Anthropic, Ollama) and Digest summarization."""

from __future__ import annotations

import json

from research_radar.llm import LLMClient, summarize_rule_based, summarize_with_llm
from research_radar.models import NewsItem


def test_llm_client_openai_and_ollama(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-demo")
    captured = {}

    def fake_post(url, payload, headers=None, timeout=60):
        captured["url"] = url
        captured["headers"] = headers
        captured["payload"] = payload
        return 200, json.dumps({"choices": [{"message": {"content": "OK"}}]})

    client = LLMClient(
        {
            "enabled": True,
            "provider": "deepseek",
            "protocol": "openai",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key_env": "LLM_API_KEY",
        },
        post_fn=fake_post,
    )
    assert client.complete("sys", "hi") == "OK"
    assert captured["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-demo"

    # Local Ollama works without API key
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    ollama = LLMClient(
        {
            "enabled": True,
            "provider": "ollama",
            "protocol": "openai",
            "base_url": "http://localhost:11434/v1",
            "model": "qwen2.5:7b",
        },
        post_fn=fake_post,
    )
    ok, msg = ollama.health_check(live=False)
    assert ok
    assert ollama.complete("sys", "hi") == "OK"


def test_llm_client_anthropic_protocol(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_KEY", "sk-ant-demo")
    captured = {}

    def fake_post(url, payload, headers=None, timeout=60):
        captured["url"] = url
        captured["headers"] = headers
        captured["payload"] = payload
        return 200, json.dumps({"content": [{"type": "text", "text": "Claude reply"}]})

    client = LLMClient(
        {
            "enabled": True,
            "provider": "claude",
            "protocol": "anthropic",
            "base_url": "https://api.anthropic.com/v1",
            "model": "claude-sonnet-4-20250514",
            "api_key_env": "ANTHROPIC_KEY",
        },
        post_fn=fake_post,
    )
    assert client.complete("sys prompt", "user prompt") == "Claude reply"
    assert captured["url"] == "https://api.anthropic.com/v1/messages"
    assert captured["headers"]["x-api-key"] == "sk-ant-demo"
    assert captured["payload"]["system"] == "sys prompt"


def test_summarize_with_llm_and_fallback(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-demo")
    items = [
        NewsItem(
            title="Latent-R1: Adaptive Latent Reasoning",
            link="https://arxiv.org/abs/2612.31836",
            summary="Switches dynamically between text and latent reasoning.",
            source_name="ArXiv cs.CL",
            category="cs.CL",
            topics=["AI Agents"],
        )
    ]

    llm_json = {
        "highlights": [
            {
                "title": "Latent-R1 实现自适应隐式推理",
                "summary": "在标准自回归中动态切换文本与隐式推理，降低延迟。",
                "links": ["https://arxiv.org/abs/2612.31836"],
            }
        ],
        "items": [
            {
                "canonical_id": "arxiv:2612.31836",
                "section": "AI Agents",
                "summary": "无需改推理框架即可在文本和离散隐式推理间切换。",
                "takeaway": "显著降低长推理链延迟与算力成本。",
                "concepts": ["Latent Reasoning", "Autoregressive LLM"],
            }
        ],
        "conclusion": "隐式推理正走向工程可用。",
    }

    client = LLMClient(
        {
            "enabled": True,
            "provider": "deepseek",
            "protocol": "openai",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
        },
        post_fn=lambda *a, **kw: (
            200,
            json.dumps({"choices": [{"message": {"content": f"```json\n{json.dumps(llm_json)}\n```"}}]}),
        ),
    )

    digest = summarize_with_llm(items, client, date_str="2026-12-23", app_name="AI 热点日报", topics=[{"name": "AI Agents"}])
    assert digest.generated_by == "llm:deepseek/deepseek-chat"
    assert digest.selected_items_count == 1
    assert digest.all_items()[0].concepts == ["Latent Reasoning", "Autoregressive LLM"]
    assert "Latent-R1" in digest.markdown
    assert "隐式推理正走向工程可用" in digest.markdown

    # Verify graceful fallback if API fails
    broken_client = LLMClient(
        {
            "enabled": True,
            "provider": "deepseek",
            "protocol": "openai",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
        },
        post_fn=lambda *a, **kw: (500, "internal error"),
    )
    fb = summarize_with_llm(items, broken_client, date_str="2026-12-23", app_name="AI 热点日报")
    assert fb.generated_by == "rule_fallback"
    assert fb.selected_items_count == 1
    assert any("LLM fallback" in e for e in fb.errors)

    # Rule-based directly
    rb = summarize_rule_based(items, date_str="2026-12-23", app_name="AI 热点日报")
    assert rb.selected_items_count == 1
