from downmusic.providers.base import SearchProvider
from downmusic.providers.kg import KugouProvider
from downmusic.providers.kw import KuwoProvider
from downmusic.providers.mg import MiguProvider
from downmusic.providers.registry import build_providers
from downmusic.providers.tx import QQProvider
from downmusic.providers.wy import NeteaseProvider

__all__ = [
    "KugouProvider",
    "KuwoProvider",
    "MiguProvider",
    "NeteaseProvider",
    "QQProvider",
    "SearchProvider",
    "build_providers",
]
