import httpx

from downmusic.providers.kg import KugouProvider
from downmusic.providers.kw import KuwoProvider
from downmusic.providers.mg import MiguProvider
from downmusic.providers.registry import build_providers
from downmusic.providers.tx import QQProvider
from downmusic.providers.wy import NeteaseProvider


def test_registry_builds_all_providers_in_default_order():
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500)))

    providers = build_providers(client)

    assert list(providers) == ["kw", "kg", "tx", "wy", "mg"]
    assert isinstance(providers["kw"], KuwoProvider)
    assert isinstance(providers["kg"], KugouProvider)
    assert isinstance(providers["tx"], QQProvider)
    assert isinstance(providers["wy"], NeteaseProvider)
    assert isinstance(providers["mg"], MiguProvider)
    assert all(provider.client is client for provider in providers.values())
