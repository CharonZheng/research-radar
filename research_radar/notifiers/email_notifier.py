"""SMTP email notifier (pure stdlib smtplib + MIME)."""

from __future__ import annotations

import html
import re
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import List, Tuple

from research_radar.config import resolve_secret
from research_radar.models import Digest
from research_radar.notifiers.base import NotifierPlugin, NotifyResult


def _md_to_simple_html(md_text: str) -> str:
    """Minimal safe Markdown-to-HTML converter for readable email rendering."""
    html_lines: List[str] = [
        '<div style="font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;line-height:1.6;max-width:720px;">'
    ]
    for raw in md_text.splitlines():
        line = raw.strip()
        if not line:
            html_lines.append("<br/>")
            continue
        esc = html.escape(line)
        esc = re.sub(
            r"\[([^\]]+)\]\((https?://[^)]+)\)",
            r'<a href="\2" target="_blank">\1</a>',
            esc,
        )
        esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
        html_lines.append(f"<p style='margin:4px 0;'>{esc}</p>")
    html_lines.append("</div>")
    return "\n".join(html_lines)


class EmailNotifier(NotifierPlugin):
    """Sends digests via standard SMTP (SSL or STARTTLS)."""

    notifier_type = "email"

    def _settings(self) -> dict:
        return {
            "host": resolve_secret(self.config, "smtp_host_env", default_env="SMTP_HOST"),
            "port": resolve_secret(self.config, "smtp_port_env", default_env="SMTP_PORT") or "465",
            "user": resolve_secret(self.config, "smtp_user_env", default_env="SMTP_USER"),
            "password": resolve_secret(self.config, "smtp_password_env", default_env="SMTP_PASSWORD"),
            "from_addr": resolve_secret(self.config, "from_env", default_env="EMAIL_FROM"),
            "to_raw": resolve_secret(self.config, "to_env", default_env="EMAIL_TO"),
            "use_ssl": bool(self.config.get("use_ssl", True)),
        }

    def validate_config(self) -> Tuple[bool, str]:
        s = self._settings()
        missing = [k for k in ("host", "user", "password", "to_raw") if not s[k]]
        if missing:
            return False, f"Missing email SMTP env vars for: {', '.join(missing)}."
        try:
            int(s["port"])
        except ValueError:
            return False, f"Invalid SMTP port: {s['port']}."
        return True, f"SMTP ready ({s['host']}:{s['port']}, ssl={s['use_ssl']})."

    def send(self, digest: Digest, dry_run: bool = False) -> NotifyResult:
        ok, msg = self.validate_config()
        s = self._settings()
        recipients = [r.strip() for r in s["to_raw"].split(",") if r.strip()]
        subject = f"{digest.app_name} · {digest.date}"
        from_addr = s["from_addr"] or s["user"]

        preview = {
            "from": from_addr,
            "to": recipients,
            "subject": subject,
            "text_length": len(digest.markdown),
        }
        if dry_run:
            return NotifyResult(
                self.notifier_id,
                self.notifier_type,
                ok,
                f"[dry-run] {msg}",
                dry_run=True,
                payload_preview=preview,
            )
        if not ok:
            return NotifyResult(self.notifier_id, self.notifier_type, False, msg)

        mime = MIMEMultipart("alternative")
        mime["Subject"] = subject
        mime["From"] = from_addr
        mime["To"] = ", ".join(recipients)
        mime.attach(MIMEText(digest.markdown, "plain", "utf-8"))
        mime.attach(MIMEText(_md_to_simple_html(digest.markdown), "html", "utf-8"))

        port = int(s["port"])
        try:
            if s["use_ssl"]:
                with smtplib.SMTP_SSL(s["host"], port, timeout=30) as server:
                    server.login(s["user"], s["password"])
                    server.sendmail(from_addr, recipients, mime.as_string())
            else:
                with smtplib.SMTP(s["host"], port, timeout=30) as server:
                    server.starttls()
                    server.login(s["user"], s["password"])
                    server.sendmail(from_addr, recipients, mime.as_string())
            return NotifyResult(
                self.notifier_id, self.notifier_type, True, f"Email sent to {len(recipients)} recipient(s)."
            )
        except Exception as exc:
            return NotifyResult(self.notifier_id, self.notifier_type, False, f"SMTP error: {exc}")
