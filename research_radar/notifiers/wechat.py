"""Personal WeChat push channels via ServerChan (Server酱) and PushPlus."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Tuple

from research_radar.config import resolve_secret
from research_radar.models import Digest
from research_radar.notifiers.base import NotifierPlugin, NotifyResult


class ServerChanNotifier(NotifierPlugin):
    """WeChat personal push via Server酱 Turbo (SCT...) or Server酱3 (sctp...)."""

    notifier_type = "wechat_serverchan"

    @property
    def sendkey(self) -> str:
        return resolve_secret(self.config, "sendkey_env", default_env="SERVERCHAN_SENDKEY")

    def _endpoint(self) -> str:
        key = self.sendkey
        m = re.match(r"^sctp(\d+)t", key, re.I)
        if m:
            return f"https://{m.group(1)}.push.ft07.com/send/{key}.send"
        return f"https://sctapi.ftqq.com/{key}.send"

    def validate_config(self) -> Tuple[bool, str]:
        if not self.sendkey:
            env_name = self.config.get("sendkey_env", "SERVERCHAN_SENDKEY")
            return False, f"Missing ServerChan SendKey in env `{env_name}`."
        return True, "ServerChan SendKey configured."

    def send(self, digest: Digest, dry_run: bool = False) -> NotifyResult:
        ok, msg = self.validate_config()
        payload = {
            "title": f"{digest.app_name} · {digest.date}"[:32],
            "desp": digest.markdown,
        }
        if dry_run:
            return NotifyResult(
                self.notifier_id,
                self.notifier_type,
                ok,
                f"[dry-run] {msg}",
                dry_run=True,
                payload_preview=payload,
            )
        if not ok:
            return NotifyResult(self.notifier_id, self.notifier_type, False, msg)

        try:
            status, body = self.post_fn(self._endpoint(), payload, timeout=30)
            if not (200 <= status < 300):
                return NotifyResult(
                    self.notifier_id, self.notifier_type, False, f"ServerChan HTTP {status}: {body[:200]}"
                )
            parsed = json.loads(body) if body.strip().startswith("{") else {}
            if parsed.get("code", 0) != 0:
                return NotifyResult(
                    self.notifier_id, self.notifier_type, False, f"ServerChan error: {body[:200]}"
                )
            return NotifyResult(self.notifier_id, self.notifier_type, True, "Sent via ServerChan.")
        except Exception as exc:
            return NotifyResult(self.notifier_id, self.notifier_type, False, f"ServerChan error: {exc}")


class PushPlusNotifier(NotifierPlugin):
    """WeChat personal/group push via PushPlus (https://www.pushplus.plus/)."""

    notifier_type = "wechat_pushplus"
    ENDPOINT = "https://www.pushplus.plus/send"

    @property
    def token(self) -> str:
        return resolve_secret(self.config, "token_env", default_env="PUSHPLUS_TOKEN")

    def validate_config(self) -> Tuple[bool, str]:
        if not self.token:
            env_name = self.config.get("token_env", "PUSHPLUS_TOKEN")
            return False, f"Missing PushPlus token in env `{env_name}`."
        return True, "PushPlus token configured."

    def send(self, digest: Digest, dry_run: bool = False) -> NotifyResult:
        ok, msg = self.validate_config()
        payload: Dict[str, Any] = {
            "token": "<redacted>" if dry_run else self.token,
            "title": f"{digest.app_name} · {digest.date}",
            "content": digest.markdown,
            "template": str(self.config.get("template") or "markdown"),
        }
        topic = str(self.config.get("topic") or "").strip()
        if topic:
            payload["topic"] = topic

        if dry_run:
            return NotifyResult(
                self.notifier_id,
                self.notifier_type,
                ok,
                f"[dry-run] {msg}",
                dry_run=True,
                payload_preview=payload,
            )
        if not ok:
            return NotifyResult(self.notifier_id, self.notifier_type, False, msg)

        try:
            status, body = self.post_fn(self.ENDPOINT, payload, timeout=30)
            if not (200 <= status < 300):
                return NotifyResult(
                    self.notifier_id, self.notifier_type, False, f"PushPlus HTTP {status}: {body[:200]}"
                )
            parsed = json.loads(body) if body.strip().startswith("{") else {}
            if parsed.get("code", 200) != 200:
                return NotifyResult(
                    self.notifier_id, self.notifier_type, False, f"PushPlus error: {body[:200]}"
                )
            return NotifyResult(self.notifier_id, self.notifier_type, True, "Sent via PushPlus.")
        except Exception as exc:
            return NotifyResult(self.notifier_id, self.notifier_type, False, f"PushPlus error: {exc}")
