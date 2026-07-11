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


class NeteaseProvider:
    source = "wy"
    url = "https://music.163.com/api/search/get/web"

    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    def search(self, query: str, limit: int) -> list[Song]:
        requested_limit = clamp_limit(limit)
        payload = request_json(
            self.client,
            "POST",
            self.url,
            self.source,
            data={"s": query, "type": 1, "limit": requested_limit, "offset": 0},
            headers=public_headers("https://music.163.com/"),
        )
        songs = []
        for item in response_list(payload, self.source, "result", "songs"):
            if not isinstance(item, dict):
                continue
            identifier = song_id(item.get("id"))
            if not identifier or not identifier.isdecimal():
                continue
            album = item.get("album")
            album_name = text(album.get("name")) if isinstance(album, dict) else text(album)
            songs.append(
                Song(
                    self.source,
                    identifier,
                    text(item.get("name")),
                    joined_names(item.get("artists")),
                    album_name,
                )
            )
        return songs[:requested_limit]
