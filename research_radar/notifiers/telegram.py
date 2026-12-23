"""Telegram Bot API notifier."""

from __future__ import annotations

import html
import json
import re
from typing import Tuple

from research_radar.config import resolve_secret
from research_radar.models import Digest
from research_radar.notifiers.base import NotifierPlugin, NotifyResult, chunk_by_utf8_bytes


def _md_to_telegram_html(md_text: str) -> str:
    esc = html.escape(md_text)
    esc = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2">\1</a>', esc)
    esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
    return esc


class TelegramNotifier(NotifierPlugin):
    """Sends HTML-formatted digests via Telegram Bot API."""

    notifier_type = "telegram"

    @property
    def bot_token(self) -> str:
        return resolve_secret(self.config, "bot_token_env", default_env="TELEGRAM_BOT_TOKEN")

    @property
    def chat_id(self) -> str:
        return resolve_secret(self.config, "chat_id_env", default_env="TELEGRAM_CHAT_ID")

    def validate_config(self) -> Tuple[bool, str]:
        if not self.bot_token:
            return False, f"Missing Telegram bot token in env `{self.config.get('bot_token_env', 'TELEGRAM_BOT_TOKEN')}`."
        if not self.chat_id:
            return False, f"Missing Telegram chat ID in env `{self.config.get('chat_id_env', 'TELEGRAM_CHAT_ID')}`."
        return True, "Telegram Bot configured."

    def send(self, digest: Digest, dry_run: bool = False) -> NotifyResult:
        ok, msg = self.validate_config()
        chunks = chunk_by_utf8_bytes(digest.markdown, max_bytes=3600)
        payloads = [
            {
                "chat_id": self.chat_id or "<unset>",
                "text": _md_to_telegram_html(chunk),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            for chunk in chunks
        ]
        if dry_run:
            return NotifyResult(
                self.notifier_id,
                self.notifier_type,
                ok,
                f"[dry-run] {msg} ({len(payloads)} message(s))",
                dry_run=True,
                payload_preview=payloads[0] if payloads else {},
            )
        if not ok:
            return NotifyResult(self.notifier_id, self.notifier_type, False, msg)

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        try:
            for idx, payload in enumerate(payloads, 1):
                status, body = self.post_fn(url, payload, timeout=30)
                if not (200 <= status < 300):
                    return NotifyResult(
                        self.notifier_id,
                        self.notifier_type,
                        False,
                        f"Telegram HTTP {status} on part {idx}: {body[:200]}",
                    )
                parsed = json.loads(body) if body.strip().startswith("{") else {}
                if not parsed.get("ok", True):
                    return NotifyResult(
                        self.notifier_id,
                        self.notifier_type,
                        False,
                        f"Telegram API error on part {idx}: {body[:200]}",
                    )
            return NotifyResult(
                self.notifier_id,
                self.notifier_type,
                True,
                f"Sent to Telegram ({len(payloads)} message(s)).",
            )
        except Exception as exc:
            return NotifyResult(self.notifier_id, self.notifier_type, False, f"Telegram error: {exc}")
