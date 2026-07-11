from pathlib import Path

import httpx
import pytest

from downmusic.app import MusicApplication
from downmusic.cache import TTLCache
from downmusic.config import AppConfig
from downmusic.errors import (
    BlockedSourceError,
    InvalidMediaError,
    ProviderError,
    RateLimitedError,
)
from downmusic.models import DownloadResult, ResolvedMedia, Song
from downmusic.rate_limit import SourceRateState


SONG = Song("kw", "123", "晴天", "周杰伦", "叶惠美")


class RecordingProvider:
    def __init__(self, result=None, error=None):
        self.result = [SONG] if result is None else result
        self.error = error
        self.calls = []

    def search(self, query, limit):
        self.calls.append((query, limit))
        if self.error is not None:
            raise self.error
        return self.result


class RecordingResolver:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = []

    def resolve(self, song, qualities=None):
        self.calls.append((song, qualities))
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


class RecordingDownloader:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = []

    def download(self, song, media):
        self.calls.append((song, media))
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


def make_app(provider, resolver=None, downloader=None, rate_state=None):
    config = AppConfig(source_priority=("kw",), search_limit=7)
    return MusicApplication(
        config=config,
        providers={"kw": provider},
        cache=TTLCache(ttl_seconds=600),
        rate_state=rate_state or SourceRateState(),
        resolver=resolver or RecordingResolver([]),
        downloader=downloader or RecordingDownloader([]),
    )


def provider_http_error(status_code):
    request = httpx.Request("GET", "https://provider.test/search")
    response = httpx.Response(status_code, request=request)
    cause = httpx.HTTPStatusError(
        f"HTTP {status_code}", request=request, response=response
    )
    error = ProviderError("provider request failed")
    error.__cause__ = cause
    return error


def test_search_uses_normalized_query_cache_key_and_configured_limit():
    provider = RecordingProvider()
    app = make_app(provider)

    first = app.search("kw", "  晴天   周杰伦  ")
    second = app.search("kw", "晴天 周杰伦")

    assert first == second == [SONG]
    assert provider.calls == [("晴天 周杰伦", 7)]


def test_search_http_429_cools_source_and_raises_rate_limited_error():
    now = [100.0]
    state = SourceRateState(clock=lambda: now[0])
    app = make_app(RecordingProvider(error=provider_http_error(429)), rate_state=state)

    with pytest.raises(RateLimitedError):
        app.search("kw", "晴天")

    now[0] = 1899.999
    assert not state.is_available("kw")
    now[0] = 1900.0
    assert state.is_available("kw")


def test_search_http_403_blocks_source_for_process():
    state = SourceRateState(clock=lambda: 100.0)
    app = make_app(RecordingProvider(error=provider_http_error(403)), rate_state=state)

    with pytest.raises(BlockedSourceError):
        app.search("kw", "晴天")

    assert not state.is_available("kw")


def test_search_rejects_unavailable_source_before_provider_call():
    state = SourceRateState(clock=lambda: 100.0)
    state.cool_down("kw")
    provider = RecordingProvider()
    app = make_app(provider, rate_state=state)

    with pytest.raises(RateLimitedError):
        app.search("kw", "晴天")

    assert provider.calls == []


def test_invalid_320k_media_resolves_only_128k_once_before_succeeding(tmp_path):
    preferred = ResolvedMedia("https://media.test/song-320.mp3", "320k")
    fallback = ResolvedMedia("https://media.test/song-128.mp3", "128k")
    result = DownloadResult(tmp_path / "song.mp3", 123)
    resolver = RecordingResolver([preferred, fallback])
    downloader = RecordingDownloader([InvalidMediaError("not audio"), result])
    app = make_app(RecordingProvider(), resolver=resolver, downloader=downloader)

    assert app.download(SONG) == result
    assert resolver.calls == [(SONG, None), (SONG, ("128k",))]
    assert downloader.calls == [(SONG, preferred), (SONG, fallback)]


@pytest.mark.parametrize(
    "error",
    [RateLimitedError("rate limited"), BlockedSourceError("blocked")],
)
def test_resolver_rate_or_block_errors_never_trigger_media_fallback(error):
    resolver = RecordingResolver([error])
    downloader = RecordingDownloader([])
    app = make_app(RecordingProvider(), resolver=resolver, downloader=downloader)

    with pytest.raises(type(error)):
        app.download(SONG)

    assert resolver.calls == [(SONG, None)]
    assert downloader.calls == []


def test_invalid_128k_media_is_not_resolved_again():
    fallback = ResolvedMedia("https://media.test/song-128.mp3", "128k")
    resolver = RecordingResolver([fallback])
    downloader = RecordingDownloader([InvalidMediaError("not audio")])
    app = make_app(RecordingProvider(), resolver=resolver, downloader=downloader)

    with pytest.raises(InvalidMediaError):
        app.download(SONG)

    assert resolver.calls == [(SONG, None)]
