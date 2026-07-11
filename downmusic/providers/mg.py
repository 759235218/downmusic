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


class MiguProvider:
    source = "mg"
    url = "https://m.music.migu.cn/migu/remoting/scr_search_tag"

    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    def search(self, query: str, limit: int) -> list[Song]:
        requested_limit = clamp_limit(limit)
        payload = request_json(
            self.client,
            "GET",
            self.url,
            self.source,
            params={"keyword": query, "pgc": 1, "rows": requested_limit, "type": 2},
            headers=public_headers("https://music.migu.cn/"),
        )
        songs = []
        for item in response_list(payload, self.source, "musics"):
            if not isinstance(item, dict):
                continue
            identifier = song_id(item.get("copyrightId"))
            if not identifier:
                continue
            songs.append(
                Song(
                    self.source,
                    identifier,
                    text(item.get("songName")),
                    text(item.get("singerName")),
                    text(item.get("albumName")),
                )
            )
        return songs[:requested_limit]
