# Interactive Music Downloader Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a tested Python CLI that searches one configured music provider at a time, lets the user select a song, resolves a temporary media URL through Huibq, and downloads one validated audio file.

**Architecture:** Provider adapters normalize five public search APIs into immutable `Song` models. A CLI orchestrates provider priority, cache, resolver quality fallback, rate-state handling, and a resumable downloader through small injected interfaces so tests never require the public services.

**Tech Stack:** Python 3.11+, httpx, pytest, standard-library `tomllib`, `dataclasses`, `pathlib`, and `time`.

## Global Constraints

- Default provider order is exactly `kw`, `kg`, `tx`, `wy`, `mg`.
- Search providers sequentially and only after explicit user input; never fan out requests.
- Display at most 10 results by default.
- Resolve `320k` first and fall back to `128k` only for ordinary unavailability.
- Keep all downloads single-threaded and resolver calls at least 3 seconds apart.
- A rate limit cools a source for 30 minutes; an IP block disables it for the process.
- Do not implement batch downloads, proxies, forwarding-header spoofing, or IP rotation.
- Automated tests must not contact public music services.

---

### Task 1: Project Core And Configuration

**Files:**
- Create: `pyproject.toml`
- Create: `config.example.toml`
- Create: `downmusic/__init__.py`
- Create: `downmusic/models.py`
- Create: `downmusic/errors.py`
- Create: `downmusic/config.py`
- Create: `downmusic/cache.py`
- Create: `downmusic/rate_limit.py`
- Test: `tests/test_config.py`
- Test: `tests/test_cache.py`
- Test: `tests/test_rate_limit.py`

**Interfaces:**
- Produces: `Song`, `ResolvedMedia`, `DownloadResult`, `AppConfig`, `load_config()`, `TTLCache`, and `SourceRateState`.

- [ ] **Step 1: Write failing core tests**

Create tests that require these exact behaviors:

```python
def test_default_config_has_conservative_provider_order(tmp_path):
    config = load_config(tmp_path / "missing.toml", env={})
    assert config.source_priority == ("kw", "kg", "tx", "wy", "mg")
    assert config.preferred_quality == "320k"
    assert config.fallback_quality == "128k"
    assert config.request_interval_seconds == 3

def test_environment_overrides_request_key(tmp_path):
    config = load_config(tmp_path / "missing.toml", env={"HUIBQ_REQUEST_KEY": "changed"})
    assert config.request_key == "changed"

def test_cache_expires_entries():
    now = [100.0]
    cache = TTLCache(ttl_seconds=10, clock=lambda: now[0])
    cache.set(("kw", "song"), [1])
    now[0] = 111.0
    assert cache.get(("kw", "song")) is None

def test_rate_state_disables_blocked_source():
    state = SourceRateState(clock=lambda: 100.0)
    state.block("kw")
    assert not state.is_available("kw")
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m pytest tests/test_config.py tests/test_cache.py tests/test_rate_limit.py -v`

Expected: collection fails because the `downmusic` modules do not exist.

- [ ] **Step 3: Implement the core models and utilities**

Use frozen dataclasses and typed exceptions. `AppConfig` must validate provider names, positive limits/timeouts, distinct supported qualities, and a non-empty request key. `load_config(path, env)` reads TOML only when the path exists, applies explicit values over defaults, then applies `HUIBQ_REQUEST_KEY`. `TTLCache` stores `(expires_at, value)` pairs. `SourceRateState` stores cooldown deadlines and a blocked set with `cool_down(source, seconds=1800)`, `block(source)`, and `is_available(source)`.

- [ ] **Step 4: Run tests and verify GREEN**

Run: `python -m pytest tests/test_config.py tests/test_cache.py tests/test_rate_limit.py -v`

Expected: all core tests pass without warnings.

- [ ] **Step 5: Commit the core**

```bash
git add pyproject.toml config.example.toml downmusic tests
git commit -m "feat: add downloader core configuration"
```

---

### Task 2: Provider Search Adapters

**Files:**
- Create: `downmusic/providers/__init__.py`
- Create: `downmusic/providers/base.py`
- Create: `downmusic/providers/kw.py`
- Create: `downmusic/providers/kg.py`
- Create: `downmusic/providers/tx.py`
- Create: `downmusic/providers/wy.py`
- Create: `downmusic/providers/mg.py`
- Create: `downmusic/providers/registry.py`
- Test: `tests/providers/test_kw.py`
- Test: `tests/providers/test_kg.py`
- Test: `tests/providers/test_tx.py`
- Test: `tests/providers/test_wy.py`
- Test: `tests/providers/test_mg.py`

**Interfaces:**
- Consumes: `Song` and typed provider errors from Task 1.
- Produces: `SearchProvider.search(query: str, limit: int) -> list[Song]` and `build_providers(client) -> dict[str, SearchProvider]`.

- [ ] **Step 1: Write failing parser tests with inline response fixtures**

Each test uses `httpx.MockTransport` and asserts exact identifier normalization:

```python
def test_kw_uses_numeric_musicrid(mock_client):
    songs = KuwoProvider(mock_client).search("晴天", 10)
    assert songs[0] == Song("kw", "228908", "晴天", "周杰伦", "叶惠美")

def test_kg_uses_file_hash(mock_client):
    songs = KugouProvider(mock_client).search("晴天", 10)
    assert songs[0].song_id == "ABCDEF0123456789ABCDEF0123456789"

def test_tx_uses_songmid(mock_client):
    songs = QQProvider(mock_client).search("晴天", 10)
    assert songs[0].song_id == "0039MnYb0qxYhV"

def test_wy_uses_numeric_song_id(mock_client):
    songs = NeteaseProvider(mock_client).search("晴天", 10)
    assert songs[0].song_id == "186016"

def test_mg_uses_copyright_id(mock_client):
    songs = MiguProvider(mock_client).search("晴天", 10)
    assert songs[0].song_id == "60054701938"
```

Fixtures must also test missing identifiers, empty lists, entity decoding, multiple artists, and malformed top-level JSON. A malformed item is skipped; a malformed response raises `ProviderResponseError`.

- [ ] **Step 2: Run provider tests and verify RED**

Run: `python -m pytest tests/providers -v`

Expected: imports fail because provider modules do not exist.

- [ ] **Step 3: Implement provider requests and normalization**

Use the provider endpoints and fields below:

```text
kw GET  https://search.kuwo.cn/r.s
   fields: abslist[].MUSICRID, SONGNAME, ARTIST, ALBUM
kg GET  https://songsearch.kugou.com/song_search_v2
   fields: data.lists[].FileHash, SongName, SingerName, AlbumName
tx POST https://u.y.qq.com/cgi-bin/musicu.fcg
   fields: req_1.data.body.song.list[].mid/title/singer/album
wy POST https://music.163.com/api/search/get/web
   fields: result.songs[].id/name/artists/album
mg GET  https://m.music.migu.cn/migu/remoting/scr_search_tag
   fields: musics[].copyrightId/songName/singerName/albumName
```

Use browser-like but stable public headers only where an endpoint requires a referer. Do not send cookies, account tokens, forged client IP headers, or embedded personal credentials. Limit values are clamped to `1..50`.

- [ ] **Step 4: Run provider tests and verify GREEN**

Run: `python -m pytest tests/providers -v`

Expected: all provider parser and request-shape tests pass.

- [ ] **Step 5: Commit provider adapters**

```bash
git add downmusic/providers tests/providers
git commit -m "feat: add music search providers"
```

---

### Task 3: Resolver And Rate-State Integration

**Files:**
- Create: `downmusic/resolver.py`
- Test: `tests/test_resolver.py`

**Interfaces:**
- Consumes: `Song`, `ResolvedMedia`, `AppConfig`, and `SourceRateState`.
- Produces: `HuibqResolver.resolve(song: Song, qualities: tuple[str, ...] | None = None) -> ResolvedMedia`.

- [ ] **Step 1: Write failing resolver tests**

```python
def test_resolver_returns_preferred_quality():
    media = resolver_with({"320k": {"code": 0, "url": "https://cdn/song.mp3"}}).resolve(SONG)
    assert media.quality == "320k"

def test_resolver_falls_back_to_128k_when_320k_is_unavailable():
    resolver = resolver_with({
        "320k": {"code": 2, "msg": "get music url failed"},
        "128k": {"code": 0, "url": "https://cdn/song.mp3"},
    })
    assert resolver.resolve(SONG).quality == "128k"

def test_resolver_cools_source_on_too_many_requests():
    resolver = resolver_with({"320k": {"code": 5, "msg": "too many requests"}})
    with pytest.raises(RateLimitedError):
        resolver.resolve(SONG)
    assert not resolver.rate_state.is_available("kw")

def test_resolver_blocks_source_without_fallback_on_block_ip():
    resolver = resolver_with({"320k": {"code": 1, "msg": "block ip"}})
    with pytest.raises(BlockedSourceError):
        resolver.resolve(SONG)
    assert resolver.calls == ["320k"]
```

- [ ] **Step 2: Run resolver tests and verify RED**

Run: `python -m pytest tests/test_resolver.py -v`

Expected: import fails because `HuibqResolver` does not exist.

- [ ] **Step 3: Implement strict resolver response handling**

Build the URL from `base_url`, quoted source, quoted ID, and quality. Send `X-Request-Key` plus `downmusic/0.1`. Accept only `http` and `https` URLs. Map HTTP/JSON rate and block signals to typed exceptions and update `SourceRateState`. Ordinary code `2` or missing media triggers quality fallback; codes `1`, `4`, `5`, and malformed responses do not masquerade as success. When `qualities` is omitted, use the configured preferred and fallback sequence; an explicit tuple lets the application retry only `128k` after media validation fails. Enforce configured minimum spacing through an injected sleeper and monotonic clock.

- [ ] **Step 4: Run resolver tests and verify GREEN**

Run: `python -m pytest tests/test_resolver.py -v`

Expected: all resolver tests pass.

- [ ] **Step 5: Commit resolver**

```bash
git add downmusic/resolver.py tests/test_resolver.py
git commit -m "feat: resolve rate-limited media urls"
```

---

### Task 4: Validated Resumable Downloader

**Files:**
- Create: `downmusic/downloader.py`
- Test: `tests/test_downloader.py`

**Interfaces:**
- Consumes: `Song`, `ResolvedMedia`, and a configured download directory.
- Produces: `sanitize_filename()`, `detect_audio_type()`, and `Downloader.download(song, media) -> DownloadResult`.

- [ ] **Step 1: Write failing downloader tests**

```python
def test_sanitize_filename_replaces_windows_invalid_characters():
    assert sanitize_filename('A<>:"/\\|?* B') == "A_________ B"

def test_downloader_rejects_json_error_page(tmp_path):
    downloader = downloader_for(b'{"error":"expired"}', "application/json", tmp_path)
    with pytest.raises(InvalidMediaError):
        downloader.download(SONG, MEDIA)
    assert not list(tmp_path.glob("*.mp3"))

def test_downloader_resumes_partial_file(tmp_path):
    part = tmp_path / "Artist - Title.mp3.part"
    part.write_bytes(b"ID3partial")
    downloader = range_aware_downloader(tmp_path)
    result = downloader.download(SONG, MEDIA)
    assert downloader.request_headers["Range"] == f"bytes={len(b'ID3partial')}-"
    assert result.path.read_bytes() == b"ID3partial-rest"
    assert not part.exists()

def test_existing_file_is_not_overwritten(tmp_path):
    existing = tmp_path / "Artist - Title.mp3"
    existing.write_bytes(b"old")
    result = downloader_for_mp3(tmp_path).download(SONG, MEDIA)
    assert result.path.name == "Artist - Title [kw-123].mp3"
    assert existing.read_bytes() == b"old"
```

- [ ] **Step 2: Run downloader tests and verify RED**

Run: `python -m pytest tests/test_downloader.py -v`

Expected: import fails because downloader functions do not exist.

- [ ] **Step 3: Implement streaming validation and finalization**

Recognize MP3 (`ID3` or MPEG frame sync), FLAC (`fLaC`), Ogg (`OggS`), MP4/M4A (`ftyp`), and WAV (`RIFF...WAVE`). Reject declared text, JSON, HTML, or XML before writing. Stream chunks, preserve valid partial files on transport interruption, restart when a server ignores `Range`, fsync, and finalize with `Path.replace`. Resolve extensions from media type, URL suffix, then signature. Sanitize names and cap the complete filename at 180 characters.

- [ ] **Step 4: Run downloader tests and verify GREEN**

Run: `python -m pytest tests/test_downloader.py -v`

Expected: all downloader tests pass and leave no temporary test artifacts.

- [ ] **Step 5: Commit downloader**

```bash
git add downmusic/downloader.py tests/test_downloader.py
git commit -m "feat: add validated resumable downloads"
```

---

### Task 5: Interactive CLI, Documentation, And Live Smoke Check

**Files:**
- Create: `downmusic/app.py`
- Create: `downmusic/cli.py`
- Create: `downmusic/__main__.py`
- Create: `README.md`
- Create: `.gitignore`
- Test: `tests/test_app.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: all components from Tasks 1-4.
- Produces: `MusicApplication`, `run_cli(app, *, input_fn=input, output_fn=print) -> int`, and `python -m downmusic`.

- [ ] **Step 1: Write failing CLI state-machine tests**

```python
def test_number_selects_song_and_downloads_it(fake_app):
    inputs = iter(["晴天 周杰伦", "1", "q"])
    code = run_cli(fake_app, input_fn=lambda _: next(inputs), output_fn=fake_app.output.append)
    assert code == 0
    assert fake_app.downloaded == [fake_app.providers["kw"].songs[0]]

def test_n_searches_next_configured_provider(fake_app):
    inputs = iter(["晴天", "n", "q"])
    run_cli(fake_app, input_fn=lambda _: next(inputs), output_fn=fake_app.output.append)
    assert fake_app.searched == ["kw", "kg"]

def test_s_returns_to_query_prompt(fake_app):
    inputs = iter(["晴天", "s", "稻香", "q"])
    run_cli(fake_app, input_fn=lambda _: next(inputs), output_fn=fake_app.output.append)
    assert fake_app.queries == ["晴天", "稻香"]
```

Add tests for invalid numbers, empty queries, unavailable providers, no results, `q` at either prompt, readable Chinese errors, and successful output paths.

Add application orchestration tests that prove search HTTP `429` cools a source, search HTTP `403` blocks it for the process, and invalid `320k` media triggers exactly one resolver call restricted to `("128k",)` before succeeding. Rate-limited and blocked resolver errors must never trigger media fallback.

- [ ] **Step 2: Run CLI tests and verify RED**

Run: `python -m pytest tests/test_cli.py -v`

Expected: import fails because the CLI does not exist.

- [ ] **Step 3: Implement the CLI and documentation**

`MusicApplication` owns provider lookup, normalized-query caching, shared source rate state, resolver calls, and downloader calls. It translates provider HTTP `429/403` into cooldown/block state. When downloading, it lets the resolver perform normal `320k -> 128k` URL fallback; if the returned `320k` media fails downloader validation, it resolves exactly `("128k",)` and retries once. It never retries blocked or rate-limited failures.

The CLI constructs one `httpx.Client(follow_redirects=True)` and all dependencies, uses the configured provider order, checks `SourceRateState` before searching, caches normalized search queries, and never searches the next source automatically. It prints indexed results and the exact controls `编号 / n / s / q`. README commands must include virtual-environment creation, `pip install -e .`, copying `config.example.toml` to `config.toml`, running `python -m downmusic`, and setting `HUIBQ_REQUEST_KEY`.

- [ ] **Step 4: Run the complete automated suite**

Run: `python -m pytest -v`

Expected: all tests pass with no public HTTP requests.

- [ ] **Step 5: Run static and package checks**

Run: `python -m compileall -q downmusic tests`

Expected: exit code 0 and no output.

Run: `python -m pip check`

Expected: `No broken requirements found.`

- [ ] **Step 6: Perform a conservative live smoke check**

Run one search for a known query against the first available provider and inspect normalized results. Do not resolve or download unless the selected media is known to be authorized for the test. Confirm timeout and Chinese error output by using an invalid resolver ID. Record the commands and observed result in the final handoff; do not add live calls to pytest.

- [ ] **Step 7: Commit the completed CLI**

```bash
git add downmusic tests README.md .gitignore config.example.toml pyproject.toml
git commit -m "feat: add interactive music downloader cli"
```
