from __future__ import annotations

import httpx

from downmusic.models import Song
from downmusic.providers.base import (
    clamp_limit,
    joined_names,
    public_headers,
    request_json,
    response_list,
    song_id,
    text,
)


class QQProvider:
    source = "tx"
    url = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"

    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    def search(self, query: str, limit: int) -> list[Song]:
        requested_limit = clamp_limit(limit)
        payload = request_json(
            self.client,
            "GET",
            self.url,
            self.source,
            params={
                "w": query,
                "p": 1,
                "n": requested_limit,
                "format": "json",
            },
            headers=public_headers("https://y.qq.com/"),
        )
        songs = []
        for item in response_list(payload, self.source, "data", "song", "list"):
            if not isinstance(item, dict):
                continue
            identifier = song_id(item.get("songmid"))
            if not identifier:
                continue
            songs.append(
                Song(
                    self.source,
                    identifier,
                    text(item.get("songname")),
                    joined_names(item.get("singer")),
                    text(item.get("albumname")),
                )
            )
        return songs[:requested_limit]
