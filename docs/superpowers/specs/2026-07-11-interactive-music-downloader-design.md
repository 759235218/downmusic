# Interactive Music Downloader Design

## Purpose

Build a Python 3 command-line program for personal, low-volume music downloads. The user enters a song name, reviews search results from one source at a time, selects the intended song, and downloads it through the Huibq resolver without opening a music application.

The program must minimize requests to public services. It will not implement batch downloads, proxy rotation, IP switching, or other rate-limit bypasses.

## User Experience

Run the program with:

```powershell
python -m downmusic
```

The main prompt accepts a song name or `q` to quit. For each query, the program searches providers in the configured priority order. The default is:

```text
kw -> kg -> tx -> wy -> mg
```

Each provider displays up to ten normalized results containing title, artist, and album. At the result prompt:

- A result number selects and downloads that song.
- `n` searches the next provider.
- `s` returns to the song-name prompt.
- `q` exits.

After a download succeeds or fails, the program returns to the song-name prompt.

## Architecture

The package has focused modules with explicit interfaces:

- `downmusic/cli.py`: interactive state machine and terminal output.
- `downmusic/config.py`: TOML and environment configuration.
- `downmusic/models.py`: immutable song, resolved-media, and download result models.
- `downmusic/app.py`: search, source-state, resolution, and download orchestration.
- `downmusic/providers/`: provider protocol, registry, HTTP client, and one adapter for each supported provider.
- `downmusic/resolver.py`: Huibq URL resolution and quality fallback.
- `downmusic/downloader.py`: validated streaming download, resume, and atomic finalization.
- `downmusic/rate_limit.py`: minimum request spacing and provider cooldown state.
- `downmusic/cache.py`: bounded, time-based in-memory search cache.

All network code depends on injected HTTP transports. Tests use deterministic local responses and do not call public music services.

## Data Model

Every search adapter returns `Song` values with these fields:

```text
source, song_id, title, artist, album
```

Provider-specific identifiers are normalized as follows:

- `kw`: numeric portion of `MUSICRID`.
- `kg`: `FileHash`.
- `tx`: `songmid`.
- `wy`: numeric song ID.
- `mg`: `copyrightId`.

The selected `Song` is passed to the resolver without reinterpretation.

## Search Providers

Adapters reproduce the provider-specific search requests and response parsing used by Huibq's MusicFree sources. They expose one operation:

```python
search(query: str, limit: int) -> list[Song]
```

Searches are sequential. Only the current provider is contacted; the next provider is contacted only after the user enters `n`. Search results are cached in memory for ten minutes by provider, normalized query, and limit.

Malformed responses, missing identifier fields, and provider failures raise typed errors with user-facing messages. One malformed result does not discard valid sibling results.

## Resolver

The resolver calls:

```text
GET https://lxmusicapi.onrender.com/url/{source}/{song_id}/{quality}
```

It sends a configurable `X-Request-Key`, defaulting to the currently published `share-v3`, and a stable application user agent. It first requests `320k`; when resolution or media validation fails for an ordinary availability reason, it tries `128k`.

It does not retry blocked or rate-limited requests. Resolver responses must contain a usable HTTP or HTTPS URL. A `code` value alone is insufficient because the public endpoint can return internally inconsistent messages.

The application layer coordinates the resolver and downloader. If a `320k` URL resolves but fails media validation, the application requests `128k` once and downloads that URL; blocked and rate-limited errors never trigger this fallback.

## Downloader

The downloader streams content into `<final-name>.part`, using a `Range` request when a partial file exists. A server that ignores the range restarts the temporary file safely. Successful completion atomically renames the temporary file.

The downloader rejects HTML, JSON, XML, and empty responses. It verifies the HTTP status, media content type when supplied, and common audio file signatures before finalization. The output extension is selected from the media content type, URL path, or detected signature, in that order.

Output filenames use `Artist - Title.ext`. Windows-invalid characters and control characters are replaced. Existing completed files are never overwritten; a source and song identifier suffix is added on collision.

## Rate Control And Error Handling

All public API requests are single-threaded. A process-wide limiter enforces at least three seconds between resolver requests. Search endpoints also use sequential requests and retry only transient transport failures, at most twice, with increasing delay.

Rate responses trigger provider state changes:

- HTTP `429`, resolver `too many requests`, or equivalent: cool down the source for 30 minutes.
- HTTP `403`, resolver `block ip`, or equivalent: disable the source for the remainder of the process.
- Timeout or temporary `5xx`: show a readable failure and allow a controlled retry.

The application never changes proxy configuration or manufactures forwarding headers to evade rate controls.

## Configuration

`config.toml` contains documented defaults:

```toml
source_priority = ["kw", "kg", "tx", "wy", "mg"]
search_limit = 10
preferred_quality = "320k"
fallback_quality = "128k"
download_dir = "downloads"
request_interval_seconds = 3
request_timeout_seconds = 15
search_cache_minutes = 10
```

`HUIBQ_REQUEST_KEY` overrides the resolver key. Invalid configuration fails at startup with a precise message rather than silently falling back.

## Testing

Tests use `pytest` and cover:

- Configuration defaults, overrides, and validation.
- Provider response parsing and identifier normalization for all five sources.
- Empty, malformed, and partially valid search responses.
- Search caching and provider priority behavior.
- `320k` to `128k` fallback.
- Rate-limit and blocked-IP cooldown behavior.
- Rejection of non-audio downloads.
- Partial-file resume and atomic finalization.
- Filename sanitization and collision behavior.
- CLI handling for result numbers, `n`, `s`, and `q`.

An opt-in smoke command may exercise live search and resolution, but it is excluded from the automated test suite to avoid consuming public-service capacity.

## Documentation And Compatibility

The README documents installation in a virtual environment, configuration, interactive use, expected limitations, and the public source's prohibition on bulk downloads. The supported runtime is Python 3.11 or newer on Windows, macOS, and Linux. Runtime dependencies are kept small; `httpx` provides HTTP streaming and testable transports, while the standard library handles TOML, paths, caching metadata, and CLI interaction.
