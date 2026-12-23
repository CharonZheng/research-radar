"""Tests for pluggable notification channels (dry-run & mocked HTTP POST)."""

from __future__ import annotations

import json

from research_radar.llm import render_digest_markdown
from research_radar.models import Digest, DigestHighlight, DigestItem
from research_radar.notifiers import dispatch_notifications
from research_radar.notifiers.feishu import (
    FeishuWebhookNotifier,
    compute_feishu_sign,
    markdown_to_feishu_post,
)


def _sample_digest(long_text: bool = False) -> Digest:
    items = [
        DigestItem(
            title="Test Paper on cs.AI",
            link="https://arxiv.org/abs/2612.99999",
            summary="A" * 300 if long_text else "Concise paper summary.",
            source_name="ArXiv cs.AI",
        )
    ]
    if long_text:
        items = items * 20
    d = Digest(
        date="2026-12-23",
        app_name="AI 热点日报",
        highlights=[DigestHighlight(title="Key Highlight", summary="Important finding.")],
        sections={"ArXiv cs.AI": items},
        conclusion="Wrap-up line.",
        selected_items_count=len(items),
    )
    d.markdown = render_digest_markdown(d)
    return d


def test_feishu_post_conversion_and_signature(monkeypatch):
    monkeypatch.setenv("FEISHU_WEBHOOK_URL", "https://open.feishu.cn/open-apis/bot/v2/hook/test")
    monkeypatch.setenv("FEISHU_WEBHOOK_SECRET", "my-secret")

    d = _sample_digest()
    post = markdown_to_feishu_post(d.markdown)
    blob = json.dumps(post, ensure_ascii=False)
    # Verify cs.AI TLD auto-link defusal ZWSP is present
    assert "cs.\u200bAI" in blob

    calls = []

    def fake_post(url, payload, headers=None, timeout=30):
        calls.append((url, payload))
        return 200, '{"code": 0, "msg": "success"}'

    notifier = FeishuWebhookNotifier(
        {"id": "feishu-bot", "enabled": True, "format": "post"},
        post_fn=fake_post,
    )
    # Dry-run makes zero HTTP calls
    dry_res = notifier.send(d, dry_run=True)
    assert dry_res.ok and dry_res.dry_run
    assert len(calls) == 0
    assert "sign" in dry_res.payload_preview
    assert dry_res.payload_preview["msg_type"] == "post"

    # Mocked live call
    live_res = notifier.send(d, dry_run=False)
    assert live_res.ok
    assert len(calls) == 1
    ts = calls[0][1]["timestamp"]
    assert calls[0][1]["sign"] == compute_feishu_sign(ts, "my-secret")


def test_all_pluggable_channels_mocked(monkeypatch):
    monkeypatch.setenv("WECOM_WEBHOOK_URL", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x")
    monkeypatch.setenv("SERVERCHAN_SENDKEY", "sctp1234tABC")
    monkeypatch.setenv("PUSHPLUS_TOKEN", "pp-token")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:ABC")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
    monkeypatch.setenv("CUSTOM_WEBHOOK_URL", "https://hooks.example.com/radar")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USER", "bot@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "pass")
    monkeypatch.setenv("EMAIL_TO", "user@example.com")

    posted_urls = []

    def fake_post(url, payload, headers=None, timeout=30):
        posted_urls.append(url)
        if "pushplus" in url:
            return 200, '{"code": 200}'
        if "telegram" in url:
            return 200, '{"ok": true}'
        return 200, '{"errcode": 0, "code": 0}'

    configs = [
        {"id": "wecom", "type": "wecom", "enabled": True},
        {"id": "sc", "type": "wechat_serverchan", "enabled": True},
        {"id": "pp", "type": "wechat_pushplus", "enabled": True},
        {"id": "tg", "type": "telegram", "enabled": True},
        {"id": "wh", "type": "webhook", "enabled": True},
        {"id": "mail", "type": "email", "enabled": True},
    ]

    # Dry-run validates all 6 without hitting network
    dry_results = dispatch_notifications(configs, _sample_digest(long_text=True), dry_run=True, post_fn=fake_post)
    assert all(r.ok for r in dry_results)
    assert posted_urls == []

    # Live send for HTTP-based channels (exclude email SMTP socket)
    http_configs = [c for c in configs if c["type"] != "email"]
    live_results = dispatch_notifications(http_configs, _sample_digest(long_text=True), dry_run=False, post_fn=fake_post)
    assert all(r.ok for r in live_results)
    # WeCom and Telegram chunked long text into multiple posts
    assert sum(1 for u in posted_urls if "qyapi.weixin.qq.com" in u) >= 2
    assert any("1234.push.ft07.com" in u for u in posted_urls)
    assert any("pushplus.plus" in u for u in posted_urls)
    assert sum(1 for u in posted_urls if "api.telegram.org" in u) >= 2
    assert any("hooks.example.com" in u for u in posted_urls)
