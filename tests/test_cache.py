from downmusic.cache import TTLCache


def test_cache_expires_entries():
    now = [100.0]
    cache = TTLCache(ttl_seconds=10, clock=lambda: now[0])
    cache.set(("kw", "song"), [1])
    now[0] = 111.0
    assert cache.get(("kw", "song")) is None


def test_cache_returns_unexpired_entry():
    cache = TTLCache(ttl_seconds=10, clock=lambda: 100.0)
    cache.set("key", "value")
    assert cache.get("key") == "value"
