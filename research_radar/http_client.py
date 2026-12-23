"""HTTP transport utilities with curl primary + urllib fallback.

Preserves the battle-tested curl-first strategy from fetch_ai_news.py to
avoid macOS LibreSSL intermittent TLS EOF failures, while working seamlessly
on Linux and Windows even if curl is absent.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple

DEFAULT_UA = "Mozilla/5.0 (compatible; research-radar/0.2)"


def _has_curl() -> bool:
    return shutil.which("curl") is not None


def http_get(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 45,
    retries: int = 3,
    use_curl: bool = True,
) -> str:
    """Fetch a URL and return UTF-8 text."""
    req_headers = {"User-Agent": DEFAULT_UA}
    if headers:
        req_headers.update(headers)

    last_err: Optional[Exception] = None
    if use_curl and _has_curl():
        for attempt in range(retries):
            cmd = [
                "curl",
                "-sS",
                "-L",
                "--fail",
                "--compressed",
                "-m",
                str(timeout),
                "--retry",
                "2",
                "--retry-all-errors",
            ]
            for k, v in req_headers.items():
                cmd.extend(["-H", f"{k}: {v}"])
            cmd.append(url)
            try:
                out = subprocess.run(cmd, capture_output=True, timeout=timeout + 30)
                if out.returncode == 0 and out.stdout:
                    return out.stdout.decode("utf-8", errors="ignore")
                err_msg = out.stderr.decode("utf-8", errors="ignore")[:300]
                last_err = RuntimeError(f"curl exit {out.returncode}: {err_msg}")
            except Exception as exc:
                last_err = exc
            if attempt < retries - 1:
                time.sleep(min(2 * (attempt + 1), 6))

    # Fallback: urllib
    for attempt in range(max(1, retries)):
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(min(2 * (attempt + 1), 6))

    raise last_err or RuntimeError(f"Failed to fetch {url}")


def http_post_json(
    url: str,
    payload: Dict[str, Any],
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 60,
    retries: int = 2,
    use_curl_fallback: bool = True,
) -> Tuple[int, str]:
    """POST JSON payload and return (http_status, response_body)."""
    req_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": DEFAULT_UA,
    }
    if headers:
        req_headers.update(headers)

    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last_err: Optional[Exception] = None

    for attempt in range(max(1, retries)):
        try:
            req = urllib.request.Request(
                url, data=body_bytes, headers=req_headers, method="POST"
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.getcode(), resp.read().decode("utf-8", errors="ignore")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore") if exc.fp else str(exc)
            # Don't retry 4xx client errors (except 429 rate limit)
            if 400 <= exc.code < 500 and exc.code != 429:
                return exc.code, err_body
            last_err = RuntimeError(f"HTTP {exc.code}: {err_body[:400]}")
        except Exception as exc:
            last_err = exc

        if attempt < retries - 1:
            time.sleep(min(2 * (attempt + 1), 6))

    if use_curl_fallback and _has_curl():
        cmd = [
            "curl",
            "-sS",
            "-X",
            "POST",
            "-m",
            str(timeout),
            "-w",
            "\n%{http_code}",
        ]
        for k, v in req_headers.items():
            cmd.extend(["-H", f"{k}: {v}"])
        cmd.extend(["--data-binary", "@-", url])
        try:
            out = subprocess.run(
                cmd,
                input=body_bytes,
                capture_output=True,
                timeout=timeout + 20,
            )
            if out.returncode == 0:
                text = out.stdout.decode("utf-8", errors="ignore")
                parts = text.rsplit("\n", 1)
                if len(parts) == 2 and parts[1].strip().isdigit():
                    return int(parts[1].strip()), parts[0]
                return 200, text
            err_msg = out.stderr.decode("utf-8", errors="ignore")[:300]
            last_err = RuntimeError(f"curl POST exit {out.returncode}: {err_msg}")
        except Exception as exc:
            last_err = exc

    raise last_err or RuntimeError(f"POST {url} failed")
