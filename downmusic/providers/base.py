from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from html import unescape
from typing import Any, Protocol, runtime_checkable

import httpx

from downmusic.errors import ProviderError, ProviderResponseError
from downmusic.models import Song


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)


@runtime_checkable
class SearchProvider(Protocol):
    def search(self, query: str, limit: int) -> list[Song]: ...


def clamp_limit(limit: int) -> int:
    return max(1, min(limit, 50))


def public_headers(referer: str) -> dict[str, str]:
    return {"User-Agent": USER_AGENT, "Referer": referer}


def request_json(
    client: httpx.Client,
    method: str,
    url: str,
    source: str,
    *,
    sleeper: Callable[[float], None] = time.sleep,
    retry_delays: Iterable[float] = (1.0, 2.0),
    **kwargs: Any,
) -> dict[str, Any]:
    delays = iter(tuple(retry_delays)[:2])
    while True:
        try:
            response = client.request(method, url, **kwargs)
            response.raise_for_status()
            break
        except httpx.HTTPStatusError as caught:
            error = caught
            retryable = caught.response.status_code >= 500
        except httpx.TransportError as caught:
            error = caught
            retryable = True
        except httpx.HTTPError as caught:
            error = caught
            retryable = False

        if retryable:
            try:
                delay = next(delays)
            except StopIteration:
                pass
            else:
                sleeper(delay)
                continue
        raise ProviderError(f"{source} search request failed: {error}") from error

    try:
        payload = response.json()
    except ValueError as exc:
        raise ProviderResponseError(f"{source} returned invalid JSON") from exc

    if not isinstance(payload, dict):
        raise ProviderResponseError(f"{source} returned an invalid response object")
    return payload


def response_list(payload: dict[str, Any], source: str, *path: str) -> list[Any]:
    value: Any = payload
    for key in path:
        if not isinstance(value, dict) or key not in value:
            raise ProviderResponseError(f"{source} response is missing {'.'.join(path)}")
        value = value[key]
    if not isinstance(value, list):
        raise ProviderResponseError(f"{source} response field {'.'.join(path)} is not a list")
    return value


def text(value: Any) -> str:
    if value is None:
        return ""
    return unescape(str(value)).strip()


def song_id(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    normalized = text(value)
    return normalized or None


def joined_names(value: Any) -> str:
    if not isinstance(value, list):
        return text(value)
    names = []
    for entry in value:
        name = text(entry.get("name")) if isinstance(entry, dict) else ""
        if name:
            names.append(name)
    return " / ".join(names)
