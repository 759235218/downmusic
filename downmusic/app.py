from __future__ import annotations

from collections.abc import Mapping

import httpx

from .cache import TTLCache
from .config import AppConfig
from .downloader import Downloader
from .errors import (
    BlockedSourceError,
    InvalidMediaError,
    ProviderError,
    RateLimitedError,
)
from .models import DownloadResult, Song
from .providers.base import SearchProvider
from .rate_limit import SourceRateState
from .resolver import HuibqResolver


class MusicApplication:
    def __init__(
        self,
        *,
        config: AppConfig,
        providers: Mapping[str, SearchProvider],
        cache: TTLCache[tuple[str, str, int], list[Song]],
        rate_state: SourceRateState,
        resolver: HuibqResolver,
        downloader: Downloader,
    ) -> None:
        self.config = config
        self.providers = dict(providers)
        self.cache = cache
        self.rate_state = rate_state
        self.resolver = resolver
        self.downloader = downloader
        self.source_priority = config.source_priority

    def is_source_available(self, source: str) -> bool:
        return source in self.providers and self.rate_state.is_available(source)

    def search(self, source: str, query: str) -> list[Song]:
        provider = self.providers.get(source)
        if provider is None:
            raise ProviderError(f"unknown search source: {source}")
        if not self.rate_state.is_available(source):
            raise RateLimitedError(f"search source {source} is temporarily unavailable")

        request_query = " ".join(query.split())
        if not request_query:
            raise ProviderError("search query must not be empty")
        cache_key = (source, request_query.casefold(), self.config.search_limit)
        cached = self.cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            songs = provider.search(request_query, self.config.search_limit)
        except ProviderError as exc:
            status_code = self._http_status_code(exc)
            if status_code == 429:
                self.rate_state.cool_down(source)
                raise RateLimitedError(f"search source {source} is rate-limited") from exc
            if status_code == 403:
                self.rate_state.block(source)
                raise BlockedSourceError(f"search source {source} is blocked") from exc
            raise

        self.cache.set(cache_key, songs)
        return songs

    def download(self, song: Song) -> DownloadResult:
        media = self.resolver.resolve(song)
        try:
            return self.downloader.download(song, media)
        except InvalidMediaError:
            if media.quality != self.config.preferred_quality:
                raise

        fallback = self.resolver.resolve(
            song,
            qualities=(self.config.fallback_quality,),
        )
        return self.downloader.download(song, fallback)

    @staticmethod
    def _http_status_code(error: BaseException) -> int | None:
        current: BaseException | None = error
        visited: set[int] = set()
        while current is not None and id(current) not in visited:
            visited.add(id(current))
            if isinstance(current, httpx.HTTPStatusError):
                return current.response.status_code
            current = current.__cause__ or current.__context__
        return None
