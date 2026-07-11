from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from downmusic.config import AppConfig
from downmusic.errors import (
    BlockedSourceError,
    MediaUnavailableError,
    RateLimitedError,
    ResolverError,
)
from downmusic.models import Song
from downmusic.rate_limit import SourceRateState
from downmusic.resolver import HuibqResolver


SONG = Song(
    source="kw",
    song_id="song/id with space",
    title="Title",
    artist="Artist",
    album="Album",
)


def resolver_with(
    responses: dict[str, Any],
    *,
    config: AppConfig | None = None,
    rate_state: SourceRateState | None = None,
    clock: Callable[[], float] = lambda: 100.0,
    sleeper: Callable[[float], None] = lambda _seconds: None,
) -> tuple[HuibqResolver, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        quality = request.url.path.rsplit("/", 1)[-1]
        response = responses[quality]
        if isinstance(response, httpx.Response):
            return response
        if isinstance(response, bytes):
            return httpx.Response(200, content=response)
        return httpx.Response(200, json=response)

    client = httpx.Client(transport=httpx.MockTransport(handle))
    resolver = HuibqResolver(
        client=client,
        config=config or AppConfig(),
        rate_state=rate_state or SourceRateState(clock=clock),
        base_url="https://resolver.test/root/",
        clock=clock,
        sleeper=sleeper,
    )
    return resolver, requests


def test_resolver_returns_preferred_quality():
    resolver, _ = resolver_with(
        {"320k": {"code": 0, "url": "https://cdn.test/song.mp3"}}
    )

    media = resolver.resolve(SONG)

    assert media.url == "https://cdn.test/song.mp3"
    assert media.quality == "320k"


def test_resolver_falls_back_to_128k_when_320k_is_unavailable():
    resolver, requests = resolver_with(
        {
            "320k": {"code": 2, "msg": "get music url failed"},
            "128k": {"code": 0, "url": "https://cdn.test/song.mp3"},
        }
    )

    assert resolver.resolve(SONG).quality == "128k"
    assert [request.url.path.rsplit("/", 1)[-1] for request in requests] == [
        "320k",
        "128k",
    ]


def test_resolver_falls_back_when_success_response_has_no_media_url():
    resolver, _ = resolver_with(
        {
            "320k": {"code": 0},
            "128k": {"code": 0, "url": "https://cdn.test/song.mp3"},
        }
    )

    assert resolver.resolve(SONG).quality == "128k"


def test_resolver_raises_when_all_requested_qualities_are_unavailable():
    resolver, _ = resolver_with(
        {
            "320k": {"code": 2, "msg": "unavailable"},
            "128k": {"code": 0, "url": None},
        }
    )

    with pytest.raises(MediaUnavailableError):
        resolver.resolve(SONG)


def test_resolver_quotes_source_and_song_id_and_sends_required_headers():
    song = Song(
        source="kw/source",
        song_id="id /?#+",
        title="Title",
        artist="Artist",
        album="Album",
    )
    resolver, requests = resolver_with(
        {"320k": {"code": 0, "url": "https://cdn.test/song.mp3"}},
        config=AppConfig(request_key="custom-key", request_timeout_seconds=7),
    )

    resolver.resolve(song)

    request = requests[0]
    assert request.url.raw_path == b"/root/kw%2Fsource/id%20%2F%3F%23%2B/320k"
    assert request.headers["X-Request-Key"] == "custom-key"
    assert request.headers["User-Agent"] == "downmusic/0.1"
    assert request.extensions["timeout"] == {
        "connect": 7,
        "read": 7,
        "write": 7,
        "pool": 7,
    }


@pytest.mark.parametrize("status", [429, 500, 503])
def test_resolver_maps_http_rate_and_server_errors_without_fallback(status):
    expected = RateLimitedError if status == 429 else ResolverError
    resolver, requests = resolver_with(
        {
            "320k": httpx.Response(status, json={"message": "failed"}),
            "128k": {"code": 0, "url": "https://cdn.test/song.mp3"},
        }
    )

    with pytest.raises(expected):
        resolver.resolve(SONG)

    assert len(requests) == 1
    assert resolver.rate_state.is_available("kw") is (status != 429)


def test_resolver_blocks_source_on_http_403_without_fallback():
    resolver, requests = resolver_with(
        {
            "320k": httpx.Response(403, json={"message": "forbidden"}),
            "128k": {"code": 0, "url": "https://cdn.test/song.mp3"},
        }
    )

    with pytest.raises(BlockedSourceError):
        resolver.resolve(SONG)

    assert len(requests) == 1
    assert not resolver.rate_state.is_available("kw")


def test_resolver_rejects_preblocked_source_before_http_request():
    state = SourceRateState(clock=lambda: 100.0)
    state.block("kw")
    resolver, requests = resolver_with({}, rate_state=state)

    with pytest.raises(BlockedSourceError):
        resolver.resolve(SONG)

    assert requests == []


def test_resolver_rejects_cooling_source_before_http_request():
    state = SourceRateState(clock=lambda: 100.0)
    state.cool_down("kw")
    resolver, requests = resolver_with({}, rate_state=state)

    with pytest.raises(RateLimitedError):
        resolver.resolve(SONG)

    assert requests == []


def test_http_403_blocks_even_when_body_claims_rate_limit():
    now = [100.0]
    state = SourceRateState(clock=lambda: now[0])
    resolver, _ = resolver_with(
        {"320k": httpx.Response(403, json={"code": 5, "msg": "rate limit"})},
        rate_state=state,
        clock=lambda: now[0],
    )

    with pytest.raises(BlockedSourceError) as exc_info:
        resolver.resolve(SONG)

    assert type(exc_info.value) is BlockedSourceError
    now[0] += 1800
    assert not state.is_available("kw")


def test_http_429_cools_even_when_body_claims_block():
    now = [100.0]
    state = SourceRateState(clock=lambda: now[0])
    resolver, _ = resolver_with(
        {"320k": httpx.Response(429, json={"code": 1, "msg": "block ip"})},
        rate_state=state,
        clock=lambda: now[0],
    )

    with pytest.raises(RateLimitedError) as exc_info:
        resolver.resolve(SONG)

    assert type(exc_info.value) is RateLimitedError
    assert not state.is_available("kw")
    now[0] += 1800
    assert state.is_available("kw")


@pytest.mark.parametrize(
    ("code", "message", "expected"),
    [
        (1, "block ip", BlockedSourceError),
        (4, "request key invalid", ResolverError),
        (5, "too many requests", RateLimitedError),
    ],
)
def test_resolver_maps_non_fallback_json_codes(code, message, expected):
    resolver, requests = resolver_with(
        {
            "320k": {"code": code, "msg": message},
            "128k": {"code": 0, "url": "https://cdn.test/song.mp3"},
        }
    )

    with pytest.raises(expected):
        resolver.resolve(SONG)

    assert len(requests) == 1
    if code == 1:
        assert not resolver.rate_state.is_available("kw")
    elif code == 5:
        assert not resolver.rate_state.is_available("kw")
    else:
        assert resolver.rate_state.is_available("kw")


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"code": 1, "msg": "rate limit exceeded"}, RateLimitedError),
        ({"code": 5, "msg": "block ip"}, BlockedSourceError),
        ({"code": 2, "msg": "ip blocked"}, BlockedSourceError),
        (
            {"code": 2, "msg": None, "message": "too many requests"},
            RateLimitedError,
        ),
        (
            {"code": 4, "msg": "ordinary", "message": "source blocked"},
            BlockedSourceError,
        ),
        ({"code": 4, "msg": "request key forbidden"}, ResolverError),
    ],
)
def test_resolver_prefers_explicit_rate_or_block_message_over_code(payload, expected):
    resolver, requests = resolver_with(
        {
            "320k": payload,
            "128k": {"code": 0, "url": "https://cdn.test/song.mp3"},
        }
    )

    with pytest.raises(expected) as exc_info:
        resolver.resolve(SONG)

    assert type(exc_info.value) is expected
    assert len(requests) == 1


def test_resolver_does_not_treat_copyright_block_as_source_block():
    resolver, _ = resolver_with(
        {
            "320k": {"code": 2, "msg": "media blocked by copyright"},
            "128k": {"code": 0, "url": "https://cdn.test/song.mp3"},
        }
    )

    assert resolver.resolve(SONG).quality == "128k"
    assert resolver.rate_state.is_available("kw")


def test_rate_message_cools_source_for_thirty_minutes():
    now = [100.0]
    state = SourceRateState(clock=lambda: now[0])
    resolver, _ = resolver_with(
        {"320k": {"code": 1, "msg": "rate limit exceeded"}},
        rate_state=state,
        clock=lambda: now[0],
    )

    with pytest.raises(RateLimitedError):
        resolver.resolve(SONG)

    assert not state.is_available("kw")
    now[0] += 1800
    assert state.is_available("kw")


def test_block_message_disables_source_for_process_lifetime():
    now = [100.0]
    state = SourceRateState(clock=lambda: now[0])
    resolver, _ = resolver_with(
        {"320k": {"code": 5, "msg": "source blocked"}},
        rate_state=state,
        clock=lambda: now[0],
    )

    with pytest.raises(BlockedSourceError):
        resolver.resolve(SONG)

    now[0] += 1800
    assert not state.is_available("kw")


@pytest.mark.parametrize(
    "response",
    [
        b"not-json",
        [],
        {"code": "0", "url": "https://cdn.test/song.mp3"},
        {"code": 3, "msg": "unexpected"},
        {"code": 0, "url": "ftp://cdn.test/song.mp3"},
        {"code": 0, "url": "//cdn.test/song.mp3"},
        {"code": 0, "url": "not a url"},
        {"code": 0, "url": "https://[broken"},
        {"code": 0, "url": "https://user@"},
        {"code": 0, "url": "https://:80/path"},
        {"code": 0, "url": "https://host:bad/path"},
        {"code": 0, "url": "https://host:0/path"},
        {"code": 0, "url": "https://host:99999/path"},
    ],
)
def test_resolver_rejects_malformed_body_or_media_url_without_fallback(response):
    resolver, requests = resolver_with(
        {
            "320k": response,
            "128k": {"code": 0, "url": "https://cdn.test/song.mp3"},
        }
    )

    with pytest.raises(ResolverError):
        resolver.resolve(SONG)

    assert len(requests) == 1


def test_resolver_uses_explicit_qualities_instead_of_configured_sequence():
    resolver, requests = resolver_with(
        {"128k": {"code": 0, "url": "https://cdn.test/song.mp3"}}
    )

    media = resolver.resolve(SONG, qualities=("128k",))

    assert media.quality == "128k"
    assert len(requests) == 1


def test_resolver_uses_configured_default_quality_sequence():
    resolver, requests = resolver_with(
        {
            "flac": {"code": 2, "msg": "unavailable"},
            "320k": {"code": 0, "url": "https://cdn.test/song.mp3"},
        },
        config=AppConfig(preferred_quality="flac", fallback_quality="320k"),
    )

    media = resolver.resolve(SONG)

    assert media.quality == "320k"
    assert [request.url.path.rsplit("/", 1)[-1] for request in requests] == [
        "flac",
        "320k",
    ]


def test_resolver_enforces_minimum_spacing_between_requests():
    now = [100.0]
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    resolver, _ = resolver_with(
        {
            "320k": {"code": 2, "msg": "unavailable"},
            "128k": {"code": 0, "url": "https://cdn.test/song.mp3"},
        },
        config=AppConfig(request_interval_seconds=4.5),
        clock=lambda: now[0],
        sleeper=sleep,
    )

    resolver.resolve(SONG)

    assert sleeps == [4.5]


def test_resolver_does_not_sleep_when_request_spacing_has_elapsed():
    now = [100.0]
    sleeps: list[float] = []
    resolver, _ = resolver_with(
        {"320k": {"code": 0, "url": "https://cdn.test/song.mp3"}},
        clock=lambda: now[0],
        sleeper=sleeps.append,
    )

    resolver.resolve(SONG)
    now[0] = 103.0
    resolver.resolve(SONG)

    assert sleeps == []


def test_resolvers_sharing_rate_state_share_request_spacing():
    now = [100.0]
    sleeps: list[float] = []
    state = SourceRateState(clock=lambda: now[0])

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    first, _ = resolver_with(
        {"320k": {"code": 0, "url": "https://cdn.test/first.mp3"}},
        rate_state=state,
        clock=lambda: now[0],
        sleeper=sleep,
    )
    second, _ = resolver_with(
        {"320k": {"code": 0, "url": "https://cdn.test/second.mp3"}},
        rate_state=state,
        clock=lambda: now[0],
        sleeper=sleep,
    )

    first.resolve(SONG)
    second.resolve(SONG)

    assert sleeps == [3.0]


def test_resolver_wraps_transport_errors():
    def fail_transport(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    client = httpx.Client(transport=httpx.MockTransport(fail_transport))
    resolver = HuibqResolver(
        client=client,
        config=AppConfig(),
        rate_state=SourceRateState(clock=lambda: 100.0),
        clock=lambda: 100.0,
        sleeper=lambda _seconds: None,
    )

    with pytest.raises(ResolverError) as exc_info:
        resolver.resolve(SONG, qualities=("320k",))

    assert isinstance(exc_info.value.__cause__, httpx.HTTPError)
