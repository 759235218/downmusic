from pathlib import Path

import httpx
import pytest

from downmusic.app import MusicApplication
from downmusic.cache import TTLCache
from downmusic.config import AppConfig
from downmusic.downloader import Downloader
from downmusic.errors import (
    BlockedSourceError,
    DownloadError,
    InvalidMediaError,
    ProviderError,
    RateLimitedError,
)
from downmusic.models import DownloadResult, ResolvedMedia, Song
from downmusic.rate_limit import SourceRateState
from downmusic.resolver import HuibqResolver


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


def make_app(provider, resolver=None, downloader=None, rate_state=None, config=None):
    config = config or AppConfig(source_priority=("kw",), search_limit=7)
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


def test_invalid_preferred_media_resolves_configured_fallback_once(tmp_path):
    config = AppConfig(
        source_priority=("kw",),
        preferred_quality="flac",
        fallback_quality="320k",
    )
    preferred = ResolvedMedia(
        "https://media.test/song.flac",
        config.preferred_quality,
    )
    fallback = ResolvedMedia(
        "https://media.test/song-320.mp3",
        config.fallback_quality,
    )
    result = DownloadResult(tmp_path / "song.mp3", 123)
    resolver = RecordingResolver([preferred, fallback])
    downloader = RecordingDownloader([InvalidMediaError("not audio"), result])
    app = make_app(
        RecordingProvider(),
        resolver=resolver,
        downloader=downloader,
        config=config,
    )

    assert app.download(SONG) == result
    assert resolver.calls == [
        (SONG, None),
        (SONG, (config.fallback_quality,)),
    ]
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


def test_invalid_non_preferred_media_is_not_resolved_again():
    config = AppConfig(
        source_priority=("kw",),
        preferred_quality="flac",
        fallback_quality="320k",
    )
    non_preferred = ResolvedMedia(
        "https://media.test/song-320.mp3",
        config.fallback_quality,
    )
    resolver = RecordingResolver([non_preferred])
    downloader = RecordingDownloader([InvalidMediaError("not audio")])
    app = make_app(
        RecordingProvider(),
        resolver=resolver,
        downloader=downloader,
        config=config,
    )

    with pytest.raises(InvalidMediaError):
        app.download(SONG)

    assert resolver.calls == [(SONG, None)]


def test_real_components_keep_preferred_partial_separate_from_configured_fallback(
    tmp_path,
):
    preferred_bytes = b"ID3preferred"
    invalid_continuation = b'{"error":"expired"}'
    requests: list[httpx.Request] = []

    class InterruptingStream(httpx.SyncByteStream):
        def __iter__(self):
            yield preferred_bytes
            raise httpx.ReadError("interrupted")

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path == "/media/preferred.mp3" and "Range" not in request.headers:
            return httpx.Response(
                200,
                headers={"Content-Type": "audio/mpeg"},
                stream=InterruptingStream(),
            )
        if path == "/media/preferred.mp3":
            end = len(preferred_bytes) + len(invalid_continuation) - 1
            return httpx.Response(
                206,
                headers={
                    "Content-Type": "audio/mpeg",
                    "Content-Range": (
                        f"bytes {len(preferred_bytes)}-{end}/{end + 1}"
                    ),
                },
                content=invalid_continuation,
            )
        if path.endswith("/flac"):
            return httpx.Response(
                200,
                json={"code": 0, "url": "https://service.test/media/preferred.mp3"},
            )
        if path.endswith("/320k"):
            return httpx.Response(
                200,
                json={"code": 0, "url": "https://service.test/media/fallback.mp3"},
            )
        if path == "/media/fallback.mp3":
            return httpx.Response(
                200,
                headers={"Content-Type": "audio/mpeg"},
                content=b"ID3fallback",
            )
        raise AssertionError(f"unexpected request: {request.url}")

    config = AppConfig(
        source_priority=("kw",),
        preferred_quality="flac",
        fallback_quality="320k",
        download_dir=tmp_path,
    )
    state = SourceRateState(clock=lambda: 100.0)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    downloader = Downloader(tmp_path, client=client)
    resolver = HuibqResolver(
        client,
        config,
        state,
        base_url="https://service.test/resolve",
        sleeper=lambda _seconds: None,
        clock=lambda: 100.0,
    )
    app = MusicApplication(
        config=config,
        providers={},
        cache=TTLCache(ttl_seconds=600),
        rate_state=state,
        resolver=resolver,
        downloader=downloader,
    )

    with pytest.raises(DownloadError):
        downloader.download(
            SONG,
            ResolvedMedia("https://service.test/media/preferred.mp3", "flac"),
        )
    preferred_part, = tmp_path.glob("*.part")
    assert preferred_part.read_bytes() == preferred_bytes

    result = app.download(SONG)

    fallback_request = next(
        request for request in requests if request.url.path == "/media/fallback.mp3"
    )
    assert "Range" not in fallback_request.headers
    assert result.path.name == "周杰伦 - 晴天.mp3"
    assert result.path.read_bytes() == b"ID3fallback"
    assert preferred_part.read_bytes() == preferred_bytes
    resolver_qualities = [
        request.url.path.rsplit("/", 1)[-1]
        for request in requests
        if request.url.path.startswith("/resolve/")
    ]
    assert resolver_qualities == ["flac", "320k"]
