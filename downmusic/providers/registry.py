from __future__ import annotations

import httpx

from downmusic.providers.base import SearchProvider
from downmusic.providers.kg import KugouProvider
from downmusic.providers.kw import KuwoProvider
from downmusic.providers.mg import MiguProvider
from downmusic.providers.tx import QQProvider
from downmusic.providers.wy import NeteaseProvider


def build_providers(client: httpx.Client) -> dict[str, SearchProvider]:
    return {
        "kw": KuwoProvider(client),
        "kg": KugouProvider(client),
        "tx": QQProvider(client),
        "wy": NeteaseProvider(client),
        "mg": MiguProvider(client),
    }
