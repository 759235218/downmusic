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
        requested_limit = clamp_limit(limit)
        payload = request_json(
            self.client,
            "GET",
            self.url,
            self.source,
            params={
                "client": "kt",
                "all": query,
                "pn": 0,
                "rn": requested_limit,
                "uid": 2574109560,
                "ver": "kwplayer_ar_8.5.4.2",
                "vipver": 1,
                "ft": "music",
                "cluster": 0,
                "strategy": 2012,
                "encoding": "utf8",
                "rformat": "json",
                "vermerge": 1,
                "mobi": 1,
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
            if not identifier.isdecimal():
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
        return songs[:requested_limit]
