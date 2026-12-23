"""Generic HTTP JSON webhook notifier (extensible interface for Discord/Slack/DingTalk/n8n)."""

from __future__ import annotations

from typing import Dict, Tuple

from research_radar.config import resolve_secret
from research_radar.models import Digest
from research_radar.notifiers.base import NotifierPlugin, NotifyResult


class GenericWebhookNotifier(NotifierPlugin):
    """Posts structured Digest JSON + Markdown to any custom HTTP webhook."""

    notifier_type = "webhook"

    @property
    def url(self) -> str:
        return resolve_secret(self.config, "url_env", default_env="CUSTOM_WEBHOOK_URL")

    @property
    def token(self) -> str:
        return resolve_secret(self.config, "token_env", default_env="CUSTOM_WEBHOOK_TOKEN")

    def validate_config(self) -> Tuple[bool, str]:
        if not self.url:
            env_name = self.config.get("url_env", "CUSTOM_WEBHOOK_URL")
            return False, f"Missing webhook URL in env `{env_name}`."
        if not self.url.startswith(("https://", "http://")):
            return False, "Webhook URL must start with https:// or http://."
        return True, "Generic webhook ready."

    def send(self, digest: Digest, dry_run: bool = False) -> NotifyResult:
        ok, msg = self.validate_config()
        payload = {
            "event": "research_radar.digest",
            "date": digest.date,
            "app_name": digest.app_name,
            "markdown": digest.markdown,
            "digest": digest.to_dict(),
        }
        if dry_run:
            return NotifyResult(
                self.notifier_id,
                self.notifier_type,
                ok,
                f"[dry-run] {msg}",
                dry_run=True,
                payload_preview={"event": payload["event"], "date": payload["date"], "markdown_len": len(digest.markdown)},
            )
        if not ok:
            return NotifyResult(self.notifier_id, self.notifier_type, False, msg)

        headers: Dict[str, str] = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            status, body = self.post_fn(self.url, payload, headers=headers, timeout=30)
            if 200 <= status < 300:
                return NotifyResult(self.notifier_id, self.notifier_type, True, f"Webhook POST succeeded ({status}).")
            return NotifyResult(
                self.notifier_id, self.notifier_type, False, f"Webhook HTTP {status}: {body[:200]}"
            )
        except Exception as exc:
            return NotifyResult(self.notifier_id, self.notifier_type, False, f"Webhook error: {exc}")
