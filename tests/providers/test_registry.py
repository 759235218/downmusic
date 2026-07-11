import httpx

from downmusic.providers.base import SearchProvider
from downmusic.providers.registry import build_providers


def test_registry_builds_all_providers_in_default_order():
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500)))

    providers = build_providers(client)

    assert list(providers) == ["kw", "kg", "tx", "wy", "mg"]
    assert all(isinstance(provider, SearchProvider) for provider in providers.values())
