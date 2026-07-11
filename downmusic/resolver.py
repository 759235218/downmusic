from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from .config import AppConfig
from .errors import (
    BlockedSourceError,
    MediaUnavailableError,
    RateLimitedError,
    ResolverError,
)
from .models import ResolvedMedia, Song
from .rate_limit import SourceRateState


DEFAULT_BASE_URL = "https://lxmusicapi.onrender.com/url"


class HuibqResolver:
    def __init__(
        self,
        client: httpx.Client,
        config: AppConfig,
        rate_state: SourceRateState,
        *,
        base_url: str = DEFAULT_BASE_URL,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client
        self.config = config
        self.rate_state = rate_state
        self.base_url = base_url.rstrip("/")
        self._sleeper = sleeper
        self._clock = clock

    def resolve(
        self,
        song: Song,
        qualities: tuple[str, ...] | None = None,
    ) -> ResolvedMedia:
        requested = qualities
        if requested is None:
            requested = (
                self.config.preferred_quality,
                self.config.fallback_quality,
            )

        for quality in requested:
            payload = self._request(song, quality)
            result = self._parse_payload(song.source, quality, payload)
            if result is not None:
                return result

        names = ", ".join(requested) or "none"
        raise MediaUnavailableError(
            f"no requested media quality is available for {song.source}:{song.song_id} "
            f"({names})"
        )

    def _request(self, song: Song, quality: str) -> dict[str, Any]:
        if self.rate_state.is_blocked(song.source):
            raise BlockedSourceError(f"resolver blocked source {song.source}")
        if self.rate_state.is_in_cooldown(song.source):
            raise RateLimitedError(f"resolver rate-limited source {song.source}")
        self._wait_for_request_slot()
        url = "/".join(
            (
                self.base_url,
                quote(song.source, safe=""),
                quote(song.song_id, safe=""),
                quote(quality, safe=""),
            )
        )

        try:
            response = self.client.get(
                url,
                headers={
                    "X-Request-Key": self.config.request_key,
                    "User-Agent": "downmusic/0.1",
                },
                timeout=self.config.request_timeout_seconds,
            )
        except httpx.HTTPError as exc:
            raise ResolverError(f"resolver request failed: {exc}") from exc

        if response.status_code == 403:
            self.rate_state.block(song.source)
            raise BlockedSourceError(f"resolver blocked source {song.source}")
        if response.status_code == 429:
            self.rate_state.cool_down(song.source)
            raise RateLimitedError(f"resolver rate-limited source {song.source}")
        if response.status_code >= 400:
            raise ResolverError(
                f"resolver returned HTTP {response.status_code} for source {song.source}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ResolverError("resolver returned malformed JSON") from exc
        if not isinstance(payload, dict):
            raise ResolverError("resolver returned a non-object JSON response")
        return payload

    def _wait_for_request_slot(self) -> None:
        self.rate_state.wait_for_request_slot(
            self.config.request_interval_seconds,
            sleeper=self._sleeper,
            clock=self._clock,
        )

    def _parse_payload(
        self,
        source: str,
        quality: str,
        payload: dict[str, Any],
    ) -> ResolvedMedia | None:
        code = payload.get("code")
        if type(code) is not int:
            raise ResolverError("resolver response has an invalid code")

        messages = tuple(
            value.lower()
            for key in ("msg", "message")
            if isinstance((value := payload.get(key)), str)
        )
        has_block_signal = any(
            signal in message
            for message in messages
            for signal in ("block ip", "ip blocked", "source blocked")
        )
        has_rate_signal = any(
            signal in message
            for message in messages
            for signal in ("too many requests", "rate limit")
        )

        if has_block_signal:
            self.rate_state.block(source)
            raise BlockedSourceError(f"resolver blocked source {source}")
        if has_rate_signal:
            self.rate_state.cool_down(source)
            raise RateLimitedError(f"resolver rate-limited source {source}")
        if code == 1:
            self.rate_state.block(source)
            raise BlockedSourceError(f"resolver blocked source {source}")
        if code == 5:
            self.rate_state.cool_down(source)
            raise RateLimitedError(f"resolver rate-limited source {source}")

        message = next((message for message in messages if message), "")
        if code == 4:
            raise ResolverError(self._message_for_code(code, message))
        if code == 2:
            return None
        if code != 0:
            raise ResolverError(self._message_for_code(code, message))

        media_url = payload.get("url")
        if media_url is None or media_url == "":
            return None
        if not isinstance(media_url, str) or not self._is_http_url(media_url):
            raise ResolverError("resolver returned an invalid media URL")
        return ResolvedMedia(url=media_url, quality=quality)

    @staticmethod
    def _is_http_url(value: str) -> bool:
        try:
            urlsplit(value)
            parsed = httpx.URL(value)
        except (httpx.InvalidURL, ValueError):
            return False
        valid_port = parsed.port is None or 1 <= parsed.port <= 65535
        return (
            parsed.scheme.lower() in {"http", "https"}
            and bool(parsed.host)
            and valid_port
        )

    @staticmethod
    def _message_for_code(code: int, message: object) -> str:
        detail = message if isinstance(message, str) and message else "unknown error"
        return f"resolver returned code {code}: {detail}"
