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
    url = "https://u.y.qq.com/cgi-bin/musicu.fcg"

    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    def search(self, query: str, limit: int) -> list[Song]:
        requested_limit = clamp_limit(limit)
        payload = request_json(
            self.client,
            "POST",
            self.url,
            self.source,
            json={
                "comm": {"ct": "24", "cv": "0"},
                "req_1": {
                    "module": "music.search.SearchCgiService",
                    "method": "DoSearchForQQMusicDesktop",
                    "param": {
                        "query": query,
                        "page_num": 1,
                        "num_per_page": requested_limit,
                        "search_type": 0,
                    },
                },
            },
            headers=public_headers("https://y.qq.com/"),
        )
        songs = []
        for item in response_list(payload, self.source, "req_1", "data", "body", "song", "list"):
            if not isinstance(item, dict):
                continue
            identifier = song_id(item.get("mid"))
            if not identifier:
                continue
            album = item.get("album")
            album_name = text(album.get("name")) if isinstance(album, dict) else text(album)
            songs.append(
                Song(
                    self.source,
                    identifier,
                    text(item.get("title")),
                    joined_names(item.get("singer")),
                    album_name,
                )
            )
        return songs[:requested_limit]
