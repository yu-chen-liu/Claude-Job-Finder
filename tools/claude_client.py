from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

if TYPE_CHECKING:
    from tools.rate_limiter import RateLimiter

T = TypeVar("T", bound=BaseModel)


@dataclass
class Usage:
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    latency_ms: int

    @property
    def cache_hit_rate(self) -> float:
        total_input = self.input_tokens + self.cache_read_tokens + self.cache_write_tokens
        if total_input == 0:
            return 0.0
        return self.cache_read_tokens / total_input


class ClaudeClient:
    """Centralized Claude API wrapper with prompt caching + rate limiting.

    Pass a ``RateLimiter`` instance to enforce RPM and concurrency limits
    across all calls made through this client.
    """

    def __init__(
        self,
        model: str = "claude-sonnet-4-6",
        rate_limiter: "RateLimiter | None" = None,
    ):
        self.model = model
        self.client = anthropic.Anthropic()
        self._rate_limiter = rate_limiter

    def call(
        self,
        system_prompt: str,
        user_message: str,
        output_schema: type[T],
        max_tokens: int = 2048,
    ) -> tuple[T, Usage]:
        """Make a single Claude API call with caching and schema validation.

        `system_prompt` is wrapped in a cacheable block. To actually hit the
        cache, it must be ≥2048 tokens for Sonnet 4.6 and ≥4096 for Haiku 4.5
        (otherwise it silently won't cache — verify via Usage.cache_hit_rate).
        """
        system_blocks = [
            {
                "type": "text",
                "text": system_prompt,
                "cache_control": {"type": "ephemeral"},
            }
        ]
        messages = [{"role": "user", "content": user_message}]

        last_error: Exception | None = None
        for attempt in range(2):
            response, latency_ms = self._api_call(max_tokens, system_blocks, messages)

            text = next(
                (b.text for b in response.content if b.type == "text"), ""
            )
            try:
                parsed_raw = json.loads(self._strip_code_fence(text))
                validated = output_schema.model_validate(parsed_raw)
            except (json.JSONDecodeError, ValidationError) as e:
                last_error = e
                if attempt == 0:
                    # Nudge the model with an explicit correction on retry
                    messages = [
                        {"role": "user", "content": user_message},
                        {"role": "assistant", "content": text},
                        {
                            "role": "user",
                            "content": (
                                f"Your previous response failed to parse: {e}. "
                                "Respond again with ONLY the JSON object, "
                                "no explanation, no code fences."
                            ),
                        },
                    ]
                    continue
                raise

            usage = Usage(
                model=self.model,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                cache_read_tokens=getattr(
                    response.usage, "cache_read_input_tokens", 0
                ) or 0,
                cache_write_tokens=getattr(
                    response.usage, "cache_creation_input_tokens", 0
                ) or 0,
                latency_ms=latency_ms,
            )
            return validated, usage

        assert last_error is not None
        raise last_error

    def _api_call(
        self,
        max_tokens: int,
        system_blocks: list[dict],
        messages: list[dict],
    ) -> tuple:
        """Execute the HTTP call, respecting the rate limiter if set."""
        if self._rate_limiter is not None:
            self._rate_limiter.acquire()
        try:
            start = time.time()
            response = self.client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system_blocks,
                messages=messages,
            )
            latency_ms = int((time.time() - start) * 1000)
        finally:
            if self._rate_limiter is not None:
                self._rate_limiter.release()
        return response, latency_ms

    @staticmethod
    def _strip_code_fence(text: str) -> str:
        """Remove ```json ... ``` or ``` ... ``` code fences if present."""
        t = text.strip()
        if t.startswith("```"):
            lines = t.split("\n")
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            t = "\n".join(lines).strip()
        return t
