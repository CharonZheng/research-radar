"""HTTP transport utilities with curl primary + urllib fallback.

Preserves the battle-tested curl-first strategy from fetch_ai_news.py to
avoid macOS LibreSSL intermittent TLS EOF failures, while working seamlessly
on Linux and Windows even if curl is absent.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, Optional, Tuple

DEFAULT_UA = "Mozilla/5.0 (compatible; research-radar/0.2)"
DEFAULT_CONNECT_TIMEOUT = 5
DEFAULT_HTTP_TIMEOUT = 10
DEFAULT_HTTP_RETRIES = 2  # Total attempts (1 initial + 1 retry)
DEFAULT_RETRY_DELAY = 1.0
DEFAULT_RETRY_MAX_DELAY = 2.0
NON_RETRYABLE_HTTP_CODES = frozenset({400, 401, 403, 404, 405, 410, 422, 451})
PROXY_ENV_VARS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)
CURL_PROXY_ERROR_CODES = frozenset({5, 7, 56})


@dataclass(frozen=True)
class HostRateRule:
    """Concurrency and start-to-start interval policy for a single host."""

    max_concurrency: int = 2
    min_interval: float = 0.0


DEFAULT_HOST_RULES: Dict[str, HostRateRule] = {
    "export.arxiv.org": HostRateRule(max_concurrency=1, min_interval=1.0),
    "rss.arxiv.org": HostRateRule(max_concurrency=2, min_interval=0.2),
    "eutils.ncbi.nlm.nih.gov": HostRateRule(max_concurrency=1, min_interval=0.4),
    "api.github.com": HostRateRule(max_concurrency=2, min_interval=0.2),
}


class HostRateLimiter:
    """Thread-safe per-host concurrency cap and polite minimum-interval limiter.

    Distinct hosts execute fully in parallel with zero cross-host locking.
    Same-host requests share a bounded semaphore and optional spacing interval
    (e.g., serializing ``export.arxiv.org`` queries to prevent HTTP 429).
    """

    def __init__(
        self,
        host_rules: Optional[Dict[str, HostRateRule]] = None,
        default_rule: Optional[HostRateRule] = None,
        arxiv_min_interval: Optional[float] = None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._rules: Dict[str, HostRateRule] = dict(DEFAULT_HOST_RULES)
        if arxiv_min_interval is not None:
            self._rules["export.arxiv.org"] = HostRateRule(
                max_concurrency=1,
                min_interval=max(0.0, float(arxiv_min_interval)),
            )
        if host_rules:
            for host, rule in host_rules.items():
                self._rules[host.lower()] = rule
        self._default_rule = default_rule or HostRateRule(max_concurrency=2, min_interval=0.0)
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._guard = threading.Lock()
        self._semaphores: Dict[str, threading.Semaphore] = {}
        self._interval_locks: Dict[str, threading.Lock] = {}
        self._last_request_ts: Dict[str, float] = {}

    def _get_host_state(
        self, host: str
    ) -> Tuple[HostRateRule, threading.Semaphore, threading.Lock]:
        key = host.lower()
        rule = self._rules.get(key, self._default_rule)
        with self._guard:
            sem = self._semaphores.get(key)
            if sem is None:
                sem = threading.Semaphore(max(1, int(rule.max_concurrency)))
                self._semaphores[key] = sem
            ilock = self._interval_locks.get(key)
            if ilock is None:
                ilock = threading.Lock()
                self._interval_locks[key] = ilock
        return rule, sem, ilock

    @contextlib.contextmanager
    def acquire(self, url: str) -> Iterator[None]:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if not host:
            yield
            return
        rule, sem, ilock = self._get_host_state(host)
        sem.acquire()
        try:
            if rule.min_interval > 0:
                with ilock:
                    now = self._clock()
                    last = self._last_request_ts.get(host)
                    if last is not None:
                        wait = rule.min_interval - (now - last)
                        if wait > 0:
                            self._sleep(wait)
                            after = self._clock()
                            now = (
                                after
                                if after >= last + rule.min_interval
                                else last + rule.min_interval
                            )
                    self._last_request_ts[host] = now
            yield
        finally:
            sem.release()

    def wrap(self, fetcher: Callable[..., str]) -> Callable[..., str]:
        """Return a rate-limited wrapper around any ``fetcher(url, ...)``."""

        def _limited(url: str, *args: Any, **kwargs: Any) -> str:
            with self.acquire(url):
                return fetcher(url, *args, **kwargs)

        return _limited


def _has_curl() -> bool:
    return shutil.which("curl") is not None


def _resolve_system_proxy(url: str) -> Optional[str]:
    """Detect OS system proxy (e.g. macOS scutil) when proxy env vars are unset.

    ``curl`` only reads proxy environment variables by default, whereas
    ``urllib`` also honors macOS System Configuration proxies. Passing the
    detected system proxy to ``curl`` avoids long direct-connect timeouts for
    hosts that require the user's configured macOS proxy.
    """
    if any(os.environ.get(k) for k in PROXY_ENV_VARS):
        return None
    parsed = urllib.parse.urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = parsed.hostname or ""
    if scheme not in ("http", "https") or not host:
        return None
    try:
        if urllib.request.proxy_bypass(host):
            return None
        proxies = urllib.request.getproxies() or {}
    except Exception:
        return None
    proxy = proxies.get(scheme) or proxies.get("all")
    if not proxy and scheme == "https":
        proxy = proxies.get("http")
    return str(proxy).strip() if proxy else None


def _build_curl_get_cmd(
    url: str,
    headers: Dict[str, str],
    timeout: int,
    connect_timeout: int,
    curl_retries: int,
    retry_delay_sec: float,
    retry_max_time: int,
    proxy: Optional[str] = None,
) -> list[str]:
    cmd = [
        "curl",
        "-sS",
        "-L",
        "--fail",
        "--compressed",
        "--connect-timeout",
        str(connect_timeout),
        "-m",
        str(timeout),
        "--retry",
        str(curl_retries),
    ]
    if curl_retries > 0:
        cmd.extend(
            [
                "--retry-delay",
                str(max(1, int(round(retry_delay_sec)))),
                "--retry-max-time",
                str(retry_max_time),
            ]
        )
    if proxy:
        cmd.extend(["-x", proxy])
    for k, v in headers.items():
        cmd.extend(["-H", f"{k}: {v}"])
    cmd.append(url)
    return cmd


def http_get(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = DEFAULT_HTTP_TIMEOUT,
    retries: int = DEFAULT_HTTP_RETRIES,
    use_curl: bool = True,
    connect_timeout: Optional[int] = None,
    retry_delay: float = DEFAULT_RETRY_DELAY,
    max_total_time: Optional[int] = None,
) -> str:
    """Fetch a URL and return UTF-8 text with bounded timeouts and fast failure.

    Uses a single ``curl`` invocation (with bounded ``--connect-timeout``,
    ``-m``, ``--retry`` without ``--retry-all-errors``, and ``--retry-max-time``)
    when ``curl`` is available, avoiding nested retry loops and unnecessary
    ``urllib`` fallback stalls. Falls back to ``urllib`` when ``curl`` is absent,
    disabled, or cannot be executed.
    """
    req_headers = {"User-Agent": DEFAULT_UA}
    if headers:
        req_headers.update(headers)

    timeout_s = max(1, int(timeout))
    conn_timeout_s = max(
        1,
        min(
            int(connect_timeout) if connect_timeout is not None else DEFAULT_CONNECT_TIMEOUT,
            timeout_s,
        ),
    )
    attempts = max(1, int(retries))
    curl_retries = max(0, attempts - 1)
    retry_delay_s = max(0.0, min(float(retry_delay), DEFAULT_RETRY_MAX_DELAY))
    total_budget_s = (
        max(timeout_s, int(max_total_time))
        if max_total_time is not None
        else (min(timeout_s * attempts, timeout_s + 5) if curl_retries > 0 else timeout_s)
    )

    last_err: Optional[Exception] = None
    curl_unavailable = not (use_curl and _has_curl())

    if not curl_unavailable:
        sys_proxy = _resolve_system_proxy(url)
        cmd = _build_curl_get_cmd(
            url=url,
            headers=req_headers,
            timeout=timeout_s,
            connect_timeout=conn_timeout_s,
            curl_retries=curl_retries,
            retry_delay_sec=retry_delay_s,
            retry_max_time=total_budget_s,
            proxy=sys_proxy,
        )
        sub_timeout = total_budget_s + 3
        try:
            out = subprocess.run(cmd, capture_output=True, timeout=sub_timeout)
            if out.returncode == 0 and out.stdout:
                return out.stdout.decode("utf-8", errors="ignore")

            # If a detected OS proxy refused/failed connection (stale system proxy),
            # retry once directly without -x so direct-reachable hosts keep working.
            if sys_proxy and out.returncode in CURL_PROXY_ERROR_CODES:
                direct_cmd = _build_curl_get_cmd(
                    url=url,
                    headers=req_headers,
                    timeout=timeout_s,
                    connect_timeout=conn_timeout_s,
                    curl_retries=0,
                    retry_delay_sec=retry_delay_s,
                    retry_max_time=timeout_s,
                    proxy=None,
                )
                direct_out = subprocess.run(
                    direct_cmd, capture_output=True, timeout=timeout_s + 3
                )
                if direct_out.returncode == 0 and direct_out.stdout:
                    return direct_out.stdout.decode("utf-8", errors="ignore")
                out = direct_out

            raw_err_lines = [
                ln.strip()
                for ln in out.stderr.decode("utf-8", errors="ignore").splitlines()
                if ln.strip()
            ]
            err_msg = " | ".join(dict.fromkeys(raw_err_lines))[:300]
            if out.returncode == 0:
                last_err = RuntimeError(f"curl exit 0: empty response for {url}")
            else:
                last_err = RuntimeError(f"curl exit {out.returncode}: {err_msg}")
            raise last_err
        except (FileNotFoundError, PermissionError, OSError) as exc:
            # curl binary cannot be invoked; fall through to urllib fallback
            last_err = exc
            curl_unavailable = True
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"curl timed out after {sub_timeout}s for {url}"
            ) from exc

    # Fallback: urllib (used only when curl is disabled, missing, or unexecutable)
    start_ts = time.monotonic()
    for attempt in range(attempts):
        remaining = total_budget_s - (time.monotonic() - start_ts)
        if attempt > 0 and remaining <= 0.5:
            break
        per_req_timeout = max(1.0, min(float(timeout_s), remaining)) if attempt > 0 else float(timeout_s)
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=per_req_timeout) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in NON_RETRYABLE_HTTP_CODES:
                raise
        except Exception as exc:
            last_err = exc

        if attempt < attempts - 1:
            delay = min(retry_delay_s * (attempt + 1), DEFAULT_RETRY_MAX_DELAY)
            if delay > 0 and (time.monotonic() - start_ts) + delay < total_budget_s:
                time.sleep(delay)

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
