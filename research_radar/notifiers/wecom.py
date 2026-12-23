"""Enterprise WeChat (企业微信) group bot webhook notifier."""

from __future__ import annotations

import json
from typing import Tuple

from research_radar.config import resolve_secret
from research_radar.models import Digest
from research_radar.notifiers.base import NotifierPlugin, NotifyResult, chunk_by_utf8_bytes


class WeComNotifier(NotifierPlugin):
    """Pushes Markdown digests to an Enterprise WeChat (企业微信) group bot."""

    notifier_type = "wecom"

    @property
    def webhook_url(self) -> str:
        return resolve_secret(self.config, "webhook_url_env", default_env="WECOM_WEBHOOK_URL")

    def validate_config(self) -> Tuple[bool, str]:
        url = self.webhook_url
        if not url:
            env_name = self.config.get("webhook_url_env", "WECOM_WEBHOOK_URL")
            return False, f"Missing WeCom webhook URL in env `{env_name}`."
        if not url.startswith(("https://", "http://")):
            return False, "WeCom webhook URL must start with https:// or http://."
        return True, "WeCom webhook ready."

    def send(self, digest: Digest, dry_run: bool = False) -> NotifyResult:
        ok, msg = self.validate_config()
        chunks = chunk_by_utf8_bytes(digest.markdown, max_bytes=3800)
        payloads = [{"msgtype": "markdown", "markdown": {"content": c}} for c in chunks]
        if dry_run:
            return NotifyResult(
                self.notifier_id,
                self.notifier_type,
                ok,
                f"[dry-run] {msg} ({len(payloads)} chunk(s))",
                dry_run=True,
                payload_preview=payloads[0] if payloads else {},
            )
        if not ok:
            return NotifyResult(self.notifier_id, self.notifier_type, False, msg)

        try:
            for idx, payload in enumerate(payloads, 1):
                status, body = self.post_fn(self.webhook_url, payload, timeout=30)
                if not (200 <= status < 300):
                    return NotifyResult(
                        self.notifier_id,
                        self.notifier_type,
                        False,
                        f"WeCom HTTP {status} on chunk {idx}: {body[:200]}",
                    )
                parsed = json.loads(body) if body.strip().startswith("{") else {}
                if parsed.get("errcode", 0) != 0:
                    return NotifyResult(
                        self.notifier_id,
                        self.notifier_type,
                        False,
                        f"WeCom API error on chunk {idx}: {body[:200]}",
                    )
            return NotifyResult(
                self.notifier_id,
                self.notifier_type,
                True,
                f"Sent to WeCom ({len(payloads)} chunk(s)).",
            )
        except Exception as exc:
            return NotifyResult(self.notifier_id, self.notifier_type, False, f"WeCom error: {exc}")
