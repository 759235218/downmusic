import httpx
import pytest

from downmusic.errors import ProviderError
from downmusic.providers.base import request_json, song_id


@pytest.mark.parametrize("value", [True, [], {"id": "broken"}])
def test_song_id_rejects_non_scalar_and_boolean_values(value):
    assert song_id(value) is None


@pytest.mark.parametrize(("value", "expected"), [(186016, "186016"), ("  MID  ", "MID")])
def test_song_id_accepts_integer_and_non_empty_string_values(value, expected):
    assert song_id(value) == expected


def test_request_json_retries_transport_errors_with_incrementing_delays():
    attempts = 0
    sleeps: list[float] = []

    def handler(request):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))

    assert request_json(
        client,
        "GET",
        "https://provider.test/search",
        "test",
        sleeper=sleeps.append,
    ) == {"ok": True}
    assert attempts == 3
    assert sleeps == [1.0, 2.0]


def test_request_json_retries_5xx_and_preserves_final_status_cause():
    attempts = 0
    sleeps: list[float] = []

    def handler(_request):
        nonlocal attempts
        attempts += 1
        return httpx.Response(503, json={"error": "unavailable"})

    client = httpx.Client(transport=httpx.MockTransport(handler))

    with pytest.raises(ProviderError) as exc_info:
        request_json(
            client,
            "GET",
            "https://provider.test/search",
            "test",
            sleeper=sleeps.append,
        )

    assert attempts == 3
    assert sleeps == [1.0, 2.0]
    assert isinstance(exc_info.value.__cause__, httpx.HTTPStatusError)
    assert exc_info.value.__cause__.response.status_code == 503


def test_request_json_preserves_final_transport_cause():
    attempts = 0
    sleeps: list[float] = []

    def handler(request):
        nonlocal attempts
        attempts += 1
        raise httpx.ReadError("disconnected", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))

    with pytest.raises(ProviderError) as exc_info:
        request_json(
            client,
            "GET",
            "https://provider.test/search",
            "test",
            sleeper=sleeps.append,
        )

    assert attempts == 3
    assert sleeps == [1.0, 2.0]
    assert isinstance(exc_info.value.__cause__, httpx.TransportError)


@pytest.mark.parametrize("status", [400, 403, 429])
def test_request_json_does_not_retry_4xx(status):
    attempts = 0
    sleeps: list[float] = []

    def handler(_request):
        nonlocal attempts
        attempts += 1
        return httpx.Response(status, json={"error": "client error"})

    client = httpx.Client(transport=httpx.MockTransport(handler))

    with pytest.raises(ProviderError) as exc_info:
        request_json(
            client,
            "GET",
            "https://provider.test/search",
            "test",
            sleeper=sleeps.append,
        )

    assert attempts == 1
    assert sleeps == []
    assert isinstance(exc_info.value.__cause__, httpx.HTTPStatusError)
    assert exc_info.value.__cause__.response.status_code == status
