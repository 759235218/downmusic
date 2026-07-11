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


class KuwoProvider:
    source = "kw"
    url = "https://search.kuwo.cn/r.s"

    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    def search(self, query: str, limit: int) -> list[Song]:
        payload = request_json(
            self.client,
            "GET",
            self.url,
            self.source,
            params={
                "all": query,
                "pn": 0,
                "rn": clamp_limit(limit),
                "ft": "music",
                "rformat": "json",
                "encoding": "utf8",
            },
            headers=public_headers("https://www.kuwo.cn/"),
        )
        songs = []
        for item in response_list(payload, self.source, "abslist"):
            if not isinstance(item, dict):
                continue
            identifier = song_id(item.get("MUSICRID"))
            if not identifier:
                continue
            if identifier.upper().startswith("MUSIC_"):
                identifier = identifier[6:]
            if not identifier:
                continue
            songs.append(
                Song(
                    self.source,
                    identifier,
                    text(item.get("SONGNAME")),
                    text(item.get("ARTIST")),
                    text(item.get("ALBUM")),
                )
            )
        return songs
