"""LLM client supporting OpenAI-compatible endpoints and native Anthropic Messages API."""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, Optional, Tuple

from research_radar.config import resolve_secret
from research_radar.http_client import http_post_json

PostJsonFn = Callable[..., Tuple[int, str]]


class LLMClient:
    """Minimal, zero-dependency HTTP client for OpenAI-compatible & Anthropic APIs."""

    def __init__(
        self,
        llm_config: Dict[str, Any],
        post_fn: Optional[PostJsonFn] = None,
    ) -> None:
        self.config = llm_config
        self.enabled = bool(llm_config.get("enabled", True))
        self.provider = str(llm_config.get("provider") or "openai").lower()
        self.protocol = str(llm_config.get("protocol") or "openai").lower()
        self.base_url = str(llm_config.get("base_url") or "").rstrip("/")
        self.model = str(llm_config.get("model") or "")
        self.api_key_env = str(llm_config.get("api_key_env") or "LLM_API_KEY")
        self.temperature = float(llm_config.get("temperature", 0.3))
        self.max_tokens = int(llm_config.get("max_tokens", 2500))
        self.timeout = int(llm_config.get("timeout", 120))
        self.post_fn: PostJsonFn = post_fn or http_post_json

    @property
    def api_key(self) -> str:
        return resolve_secret(self.config, "api_key_env", default_env="LLM_API_KEY")

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> str:
        if not self.enabled:
            raise RuntimeError("LLM is disabled in config.yaml (llm.enabled: false).")
        if not self.base_url or not self.model:
            raise ValueError("llm.base_url and llm.model must be configured.")

        if self.protocol == "anthropic":
            return self._call_anthropic(
                system_prompt,
                user_prompt,
                max_tokens=max_tokens or self.max_tokens,
                temperature=self.temperature if temperature is None else temperature,
            )
        return self._call_openai(
            system_prompt,
            user_prompt,
            max_tokens=max_tokens or self.max_tokens,
            temperature=self.temperature if temperature is None else temperature,
        )

    def _call_openai(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
    ) -> str:
        url = (
            self.base_url
            if self.base_url.endswith("/chat/completions")
            else f"{self.base_url}/chat/completions"
        )
        headers: Dict[str, str] = {}
        key = self.api_key
        if key:
            headers["Authorization"] = f"Bearer {key}"
        elif self.provider in ("ollama", "local") or (
            self.provider == "custom" and self.base_url.startswith(("http://127.0.0.1:", "http://localhost:"))
        ):
            headers["Authorization"] = "Bearer local"
        else:
            raise RuntimeError(
                f"Missing LLM API key: please set `{self.api_key_env}` in `.env` or environment."
            )

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        status, body = self.post_fn(url, payload, headers=headers, timeout=self.timeout)
        if status < 200 or status >= 300:
            raise RuntimeError(f"LLM API error ({status}): {body[:400]}")

        data = json.loads(body)
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"LLM returned no choices: {body[:300]}")
        msg = choices[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):
            parts = [p.get("text", "") for p in content if isinstance(p, dict)]
            return "".join(parts).strip()
        return str(content or "").strip()

    def _call_anthropic(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
    ) -> str:
        url = (
            self.base_url
            if self.base_url.endswith("/messages")
            else f"{self.base_url}/messages"
        )
        key = self.api_key
        if not key:
            raise RuntimeError(
                f"Missing Anthropic API key: please set `{self.api_key_env}` in `.env`."
            )
        headers = {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        }
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        status, body = self.post_fn(url, payload, headers=headers, timeout=self.timeout)
        if status < 200 or status >= 300:
            raise RuntimeError(f"Anthropic API error ({status}): {body[:400]}")

        data = json.loads(body)
        blocks = data.get("content") or []
        texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(texts).strip()

    def health_check(self, live: bool = False) -> Tuple[bool, str]:
        """Check LLM configuration (and optionally send a minimal live ping)."""
        if not self.enabled:
            return True, "LLM disabled (using rule-based summarizer fallback)."
        if not self.base_url or not self.model:
            return False, "Missing llm.base_url or llm.model."
        key_optional = self.provider in ("ollama", "local") or (
            self.provider == "custom" and self.base_url.startswith(("http://127.0.0.1:", "http://localhost:"))
        )
        if not key_optional and not self.api_key:
            return (
                False,
                f"Missing API key in env `{self.api_key_env}` (provider={self.provider}).",
            )
        if not live:
            key_status = "configured" if self.api_key else "not required (local endpoint)"
            return (
                True,
                f"Config valid: provider={self.provider}, protocol={self.protocol}, "
                f"model={self.model}, base_url={self.base_url}, key={key_status} (offline check).",
            )
        try:
            reply = self.complete(
                "You are a connectivity test assistant.",
                "Reply with exactly: OK",
                max_tokens=16,
                temperature=0.0,
            )
            return True, f"Live LLM ping succeeded ({self.model}): {reply[:60]!r}"
        except Exception as exc:
            return False, f"Live LLM ping failed: {exc}"
