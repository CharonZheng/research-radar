"""Feishu / Lark notification plugins (Custom Bot Webhook + legacy lark-cli).

Preserves the exact native `post` rich-text JSON rendering from `build_post.py`
(including the zero-width space fix to prevent Feishu auto-linking `cs.AI`/`cs.CL`).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import shutil
import subprocess
import time
from typing import Any, Dict, List, Tuple

from research_radar.config import resolve_secret
from research_radar.models import Digest
from research_radar.notifiers.base import NotifierPlugin, NotifyResult

BOLD_LINKS = re.compile(r"^\s*[-*]\s+\[([^\]]+)\]\(([^)]+)\)\s*(?:—|--|-)?\s*(.*)$")
PLAIN_LINK = re.compile(r"^\s*\[([^\]]+)\]\(([^)]+)\)\s*(?:—|--|-)?\s*(.*)$")
BOLD = re.compile(r"^\*\*(.+)\*\*$")
NUM_ITEM = re.compile(r"^\s*(\d+)\.\s+(.*)$")
HEADING = re.compile(r"^\s*#{1,6}\s+(.*)$")
HEADING_LINK = re.compile(r"^\s*\[([^\]]+)\]\(([^)]+)\)\s*$")
ZWSP = "\u200b"
AUTO_LINK_TLD = re.compile(r"\b(cs)\.(AI|LG|CL|io|sh|dev)\b")


def defuse_auto_link(text: str) -> str:
    """Insert ZWSP after dot so Feishu does not auto-link cs.AI / cs.CL as URLs."""
    return AUTO_LINK_TLD.sub(lambda m: m.group(1) + "." + ZWSP + m.group(2), text)


def _inline(text: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    pos = 0
    for m in re.finditer(r"\*\*(.+?)\*\*", text):
        if m.start() > pos:
            out.append({"tag": "text", "text": defuse_auto_link(text[pos : m.start()])})
        out.append({"tag": "text", "text": defuse_auto_link(m.group(1)), "style": ["bold"]})
        pos = m.end()
    if pos < len(text):
        out.append({"tag": "text", "text": defuse_auto_link(text[pos:])})
    return out or [{"tag": "text", "text": ""}]


def _row(elements: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [e for e in elements if e.get("text") or e.get("href")]


def markdown_to_feishu_post(md_text: str, title: str = "") -> Dict[str, Any]:
    """Convert digest Markdown to Feishu native `post` JSON (`zh_cn`)."""
    rows: List[List[Dict[str, Any]]] = []
    for raw in md_text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue

        m = BOLD.match(line.strip())
        if m:
            rows.append(
                _row([{"tag": "text", "text": defuse_auto_link(m.group(1)), "style": ["bold"]}])
            )
            continue

        m = NUM_ITEM.match(line)
        if m:
            body = _inline(m.group(2))
            rows.append(_row([{"tag": "text", "text": m.group(1) + ". "}] + body))
            continue

        m = HEADING.match(line)
        if m:
            head = m.group(1).strip()
            hl = HEADING_LINK.match(head)
            if hl:
                rows.append(
                    _row(
                        [{"tag": "a", "text": hl.group(1), "href": hl.group(2), "style": ["bold"]}]
                    )
                )
            else:
                rows.append(
                    _row([{"tag": "text", "text": defuse_auto_link(head), "style": ["bold"]}])
                )
            continue

        m = BOLD_LINKS.match(line) or PLAIN_LINK.match(line)
        if m:
            link_title, href, desc = m.group(1), m.group(2), m.group(3).strip()
            els: List[Dict[str, Any]] = [
                {"tag": "text", "text": "• "},
                {"tag": "a", "text": defuse_auto_link(link_title), "href": href},
            ]
            if desc:
                els.append({"tag": "text", "text": " — " + defuse_auto_link(desc)})
            rows.append(_row(els))
            continue

        rows.append(_row(_inline(line)))

    return {"zh_cn": {"title": title, "content": rows}}


def compute_feishu_sign(timestamp: str, secret: str) -> str:
    """Compute Feishu custom bot webhook HMAC-SHA256 signature."""
    string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
    digest = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


class FeishuWebhookNotifier(NotifierPlugin):
    """Feishu / Lark Custom Group Bot Webhook notifier."""

    notifier_type = "feishu_webhook"

    @property
    def webhook_url(self) -> str:
        return resolve_secret(self.config, "webhook_url_env", default_env="FEISHU_WEBHOOK_URL")

    @property
    def secret(self) -> str:
        return resolve_secret(self.config, "secret_env", default_env="FEISHU_WEBHOOK_SECRET")

    def validate_config(self) -> Tuple[bool, str]:
        url = self.webhook_url
        if not url:
            env_name = self.config.get("webhook_url_env", "FEISHU_WEBHOOK_URL")
            return False, f"Missing Feishu webhook URL in env `{env_name}`."
        if not url.startswith(("https://", "http://")):
            return False, "Feishu webhook URL must start with https:// or http://."
        sig_note = "signed" if self.secret else "unsigned"
        return True, f"Feishu webhook ready (format={self.config.get('format', 'post')}, {sig_note})."

    def build_payload(self, digest: Digest) -> Dict[str, Any]:
        fmt = str(self.config.get("format") or "post").lower()
        if fmt == "text":
            payload: Dict[str, Any] = {
                "msg_type": "text",
                "content": {"text": digest.markdown},
            }
        else:
            payload = {
                "msg_type": "post",
                "content": {"post": markdown_to_feishu_post(digest.markdown)},
            }

        if self.secret:
            ts = str(int(time.time()))
            payload["timestamp"] = ts
            payload["sign"] = compute_feishu_sign(ts, self.secret)
        return payload

    def send(self, digest: Digest, dry_run: bool = False) -> NotifyResult:
        ok, msg = self.validate_config()
        payload = self.build_payload(digest)
        if dry_run:
            return NotifyResult(
                notifier_id=self.notifier_id,
                notifier_type=self.notifier_type,
                ok=ok,
                message=f"[dry-run] {msg}" if ok else f"[dry-run] Invalid config: {msg}",
                dry_run=True,
                payload_preview=payload,
            )
        if not ok:
            return NotifyResult(self.notifier_id, self.notifier_type, False, msg)

        try:
            status, body = self.post_fn(self.webhook_url, payload, timeout=30)
            if 200 <= status < 300:
                parsed = json.loads(body) if body.strip().startswith("{") else {}
                code = parsed.get("code", parsed.get("StatusCode", 0))
                if code == 0:
                    return NotifyResult(self.notifier_id, self.notifier_type, True, "Sent to Feishu webhook.")
                return NotifyResult(
                    self.notifier_id,
                    self.notifier_type,
                    False,
                    f"Feishu API returned error code {code}: {body[:240]}",
                )
            return NotifyResult(
                self.notifier_id,
                self.notifier_type,
                False,
                f"Feishu HTTP {status}: {body[:240]}",
            )
        except Exception as exc:
            return NotifyResult(self.notifier_id, self.notifier_type, False, f"Feishu send error: {exc}")


class FeishuLarkCliNotifier(NotifierPlugin):
    """Feishu notifier wrapping `lark-cli im +messages-send` (compatible with existing setup)."""

    notifier_type = "feishu_lark_cli"

    @property
    def chat_id(self) -> str:
        return resolve_secret(self.config, "chat_id_env", default_env="FEISHU_CHAT_ID")

    @property
    def cli_path(self) -> str:
        return str(self.config.get("cli_path") or "lark-cli")

    def validate_config(self) -> Tuple[bool, str]:
        if not self.chat_id:
            env_name = self.config.get("chat_id_env", "FEISHU_CHAT_ID")
            return False, f"Missing Feishu chat ID in env `{env_name}`."
        if shutil.which(self.cli_path) is None:
            return False, f"`{self.cli_path}` binary not found on PATH."
        return True, f"lark-cli ready (bin={self.cli_path}, chat_id configured)."

    def send(self, digest: Digest, dry_run: bool = False) -> NotifyResult:
        post_json = markdown_to_feishu_post(digest.markdown)
        ok, msg = self.validate_config()
        if dry_run:
            return NotifyResult(
                notifier_id=self.notifier_id,
                notifier_type=self.notifier_type,
                ok=ok,
                message=f"[dry-run] {msg}" if ok else f"[dry-run] {msg}",
                dry_run=True,
                payload_preview=post_json,
            )
        if not ok:
            return NotifyResult(self.notifier_id, self.notifier_type, False, msg)

        cmd = [
            self.cli_path,
            "im",
            "+messages-send",
            "--chat-id",
            self.chat_id,
            "--content",
            json.dumps(post_json, ensure_ascii=False),
            "--msg-type",
            "post",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
            if proc.returncode == 0:
                return NotifyResult(self.notifier_id, self.notifier_type, True, "Sent via lark-cli.")
            return NotifyResult(
                self.notifier_id,
                self.notifier_type,
                False,
                f"lark-cli exit {proc.returncode}: {(proc.stderr or proc.stdout)[:240]}",
            )
        except Exception as exc:
            return NotifyResult(self.notifier_id, self.notifier_type, False, f"lark-cli error: {exc}")


class FeishuAppNotifier(NotifierPlugin):
    """Send a post to a chat with an internal Feishu app."""

    notifier_type = "feishu_app"
    token_url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
    message_url = "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id"

    def validate_config(self) -> Tuple[bool, str]:
        missing = [name for field, name in (("app_id_env", "FEISHU_APP_ID"),
                    ("app_secret_env", "FEISHU_APP_SECRET"), ("chat_id_env", "FEISHU_CHAT_ID"))
                   if not resolve_secret(self.config, field, default_env=name)]
        return (not missing, "Feishu app credentials configured." if not missing else "Missing Feishu app settings.")

    def send(self, digest: Digest, dry_run: bool = False) -> NotifyResult:
        ok, message = self.validate_config()
        if dry_run or not ok:
            return NotifyResult(self.notifier_id, self.notifier_type, ok, message, dry_run=dry_run)
        app_id = resolve_secret(self.config, "app_id_env", default_env="FEISHU_APP_ID")
        app_secret = resolve_secret(self.config, "app_secret_env", default_env="FEISHU_APP_SECRET")
        chat_id = resolve_secret(self.config, "chat_id_env", default_env="FEISHU_CHAT_ID")
        try:
            status, body = self.post_fn(self.token_url, {"app_id": app_id, "app_secret": app_secret}, timeout=30)
            token_data = json.loads(body)
            if status != 200 or token_data.get("code") != 0 or not token_data.get("tenant_access_token"):
                return NotifyResult(self.notifier_id, self.notifier_type, False, "Feishu app authentication failed.")
            payload = {"receive_id": chat_id, "msg_type": "post",
                       "content": json.dumps(markdown_to_feishu_post(digest.markdown), ensure_ascii=False)}
            status, body = self.post_fn(self.message_url, payload,
                                        headers={"Authorization": f"Bearer {token_data['tenant_access_token']}"}, timeout=30)
            result = json.loads(body)
            success = 200 <= status < 300 and result.get("code") == 0
            return NotifyResult(self.notifier_id, self.notifier_type, success,
                                "Sent via Feishu app." if success else "Feishu app message failed.")
        except Exception as exc:
            return NotifyResult(self.notifier_id, self.notifier_type, False,
                                f"Feishu app request failed ({type(exc).__name__}).")
