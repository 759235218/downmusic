from __future__ import annotations

import httpx

from downmusic.models import Song
from downmusic.providers.base import (
    clamp_limit,
    public_headers,
    request_json,
    response_list,
    song_id,
    text,
)


class KugouProvider:
    source = "kg"
    url = "https://songsearch.kugou.com/song_search_v2"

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
                "keyword": query,
                "page": 1,
                "pagesize": requested_limit,
                "userid": -1,
                "clientver": "",
                "platform": "WebFilter",
                "filter": 2,
                "iscorrection": 1,
                "privilege_filter": 0,
            },
            headers=public_headers("https://www.kugou.com/"),
        )
        songs = []
        for item in response_list(payload, self.source, "data", "lists"):
            if not isinstance(item, dict):
                continue
            identifier = song_id(item.get("FileHash"))
            if not identifier:
                continue
            songs.append(
                Song(
                    self.source,
                    identifier,
                    text(item.get("SongName")),
                    text(item.get("SingerName")),
                    text(item.get("AlbumName")),
                )
            )
        return songs[:requested_limit]
