from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable, Iterator
from pathlib import Path

import httpx
import pytest

from downmusic.downloader import Downloader, detect_audio_type, sanitize_filename
from downmusic.errors import DownloadError, InvalidMediaError
from downmusic.models import ResolvedMedia, Song


SONG = Song(
    source="kw",
    song_id="123",
    title="Title",
    artist="Artist",
    album="Album",
)
MEDIA = ResolvedMedia(url="https://cdn.test/audio.mp3", quality="320k")


class ChunkStream(httpx.SyncByteStream):
    def __init__(self, chunks: Iterable[bytes | Exception]) -> None:
        self._chunks = chunks

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self._chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


def identity_part_path(
    tmp_path: Path,
    song: Song,
    extension: str,
    quality: str = "320k",
) -> Path:
    raw_identity = f"{song.source}\0{song.song_id}\0{quality}"
    digest = hashlib.sha256(raw_identity.encode("utf-8")).hexdigest()[:8]
    identity = sanitize_filename(
        f"{song.source}-{song.song_id}-{quality}", max_length=48
    )
    stem = sanitize_filename(f"{song.artist} - {song.title}")
    suffix = f" [{identity}-{digest}].{extension}.part"
    stem = stem[: 180 - len(suffix)].rstrip(" .") or "_"
    return tmp_path / f"{stem}{suffix}"


def downloader_with_response(
    tmp_path: Path,
    body: bytes = b"ID3audio",
    *,
    content_type: str = "audio/mpeg",
    status_code: int = 200,
    headers: dict[str, str] | None = None,
    media: ResolvedMedia = MEDIA,
) -> tuple[Downloader, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        response_headers = {"Content-Type": content_type}
        response_headers.update(headers or {})
        return httpx.Response(status_code, headers=response_headers, content=body)

    client = httpx.Client(transport=httpx.MockTransport(handle))
    return Downloader(tmp_path, client=client), requests


def test_sanitize_filename_replaces_windows_invalid_characters():
    assert sanitize_filename('A<>:"/\\|?* B') == "A_________ B"


@pytest.mark.parametrize("name", ["CON", "prn.txt", "AUX", "nul.log", "COM1", "lpt9"])
def test_sanitize_filename_avoids_windows_reserved_names(name):
    assert sanitize_filename(name).startswith("_")


def test_sanitize_filename_removes_control_characters_and_trailing_spaces_or_dots():
    assert sanitize_filename("A\x00B. . ") == "A_B"
    assert sanitize_filename(" . ") == "_"


def test_sanitize_filename_rechecks_reserved_name_after_truncating():
    assert sanitize_filename("CONX", max_length=3) == "_CO"


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (b"ID3payload", "mp3"),
        (b"\xff\xfbpayload", "mp3"),
        (b"fLaCpayload", "flac"),
        (b"OggSpayload", "ogg"),
        (b"\x00\x00\x00\x18ftypM4A payload", "m4a"),
        (b"RIFF\x10\x00\x00\x00WAVEpayload", "wav"),
    ],
)
def test_detect_audio_type_recognizes_supported_signatures(header, expected):
    assert detect_audio_type(header) == expected


@pytest.mark.parametrize(
    "payload",
    [
        b'{"error":"expired"}',
        b"  <html><body>expired</body></html>",
        b"<?xml version='1.0'?><error />",
        b"plain text error",
        b"",
    ],
)
def test_downloader_rejects_non_audio_payloads_by_signature(tmp_path, payload):
    downloader, _ = downloader_with_response(
        tmp_path, payload, content_type="application/octet-stream"
    )

    with pytest.raises(InvalidMediaError):
        downloader.download(SONG, MEDIA)

    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "content_type",
    ["application/json", "application/problem+json", "text/html", "application/xml"],
)
def test_downloader_rejects_declared_text_content_before_writing(
    tmp_path, content_type
):
    downloader, _ = downloader_with_response(
        tmp_path, b"ID3not-actually-used", content_type=content_type
    )

    with pytest.raises(InvalidMediaError):
        downloader.download(SONG, MEDIA)

    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("content_type", "url", "payload", "expected_suffix"),
    [
        ("audio/flac", "https://cdn.test/audio.ogg", b"fLaCdata", ".flac"),
        ("application/octet-stream", "https://cdn.test/audio.ogg?token=1", b"OggSdata", ".ogg"),
        ("application/octet-stream", "https://cdn.test/stream", b"fLaCdata", ".flac"),
    ],
)
def test_extension_priority_is_content_type_then_url_then_signature(
    tmp_path, content_type, url, payload, expected_suffix
):
    media = ResolvedMedia(url=url, quality="lossless")
    downloader, _ = downloader_with_response(
        tmp_path, payload, content_type=content_type, media=media
    )

    result = downloader.download(SONG, media)

    assert result.path.suffix == expected_suffix


def test_complete_filename_is_capped_at_180_characters(tmp_path):
    song = Song("kw", "123", "T" * 150, "A" * 150, "Album")
    downloader, _ = downloader_with_response(tmp_path)

    result = downloader.download(song, MEDIA)

    assert len(result.path.name) == 180
    assert result.path.suffix == ".mp3"
    assert result.path.parent == tmp_path


def test_song_metadata_cannot_escape_download_directory(tmp_path):
    song = Song("../kw", "../123", "../../Title", "../Artist", "Album")
    downloader, _ = downloader_with_response(tmp_path)

    result = downloader.download(song, MEDIA)

    assert result.path.resolve().parent == tmp_path.resolve()


def test_downloader_resumes_partial_file(tmp_path):
    partial = b"ID3partial"
    rest = b"-rest"
    part = identity_part_path(tmp_path, SONG, "mp3")
    part.write_bytes(partial)
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            206,
            headers={
                "Content-Type": "audio/mpeg",
                "Content-Range": f"bytes {len(partial)}-{len(partial) + len(rest) - 1}/{len(partial) + len(rest)}",
            },
            content=rest,
        )

    client = httpx.Client(transport=httpx.MockTransport(handle))
    result = Downloader(tmp_path, client=client).download(SONG, MEDIA)

    assert requests[0].headers["Range"] == f"bytes={len(partial)}-"
    assert requests[0].headers["Accept-Encoding"] == "identity"
    assert result.path.read_bytes() == partial + rest
    assert result.resumed is True
    assert result.size_bytes == len(partial + rest)
    assert not part.exists()


@pytest.mark.parametrize(
    "url", ["https://cdn.test/stream", "https://cdn.test/wrong.ogg"]
)
def test_downloader_finds_partial_file_named_from_actual_media_type(tmp_path, url):
    media = ResolvedMedia(url=url, quality="lossless")
    partial = b"fLaCpartial"

    def interrupt(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "audio/flac"},
            stream=ChunkStream([partial, httpx.ReadError("interrupted")]),
        )

    first_client = httpx.Client(transport=httpx.MockTransport(interrupt))
    with pytest.raises(DownloadError):
        Downloader(tmp_path, client=first_client).download(SONG, media)

    part = identity_part_path(tmp_path, SONG, "flac", "lossless")
    assert part.read_bytes() == partial
    requests: list[httpx.Request] = []

    def resume(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        rest = b"-rest"
        return httpx.Response(
            206,
            headers={
                "Content-Type": "audio/flac",
                "Content-Range": f"bytes {len(partial)}-{len(partial) + len(rest) - 1}/{len(partial) + len(rest)}",
            },
            content=rest,
        )

    second_client = httpx.Client(transport=httpx.MockTransport(resume))
    result = Downloader(tmp_path, client=second_client).download(SONG, media)

    assert requests[0].headers["Range"] == f"bytes={len(partial)}-"
    assert result.path.name == "Artist - Title.flac"
    assert result.path.read_bytes() == partial + b"-rest"


def test_server_ignoring_range_safely_restarts_download(tmp_path):
    part = identity_part_path(tmp_path, SONG, "mp3")
    part.write_bytes(b"ID3stale")
    downloader, requests = downloader_with_response(tmp_path, b"ID3fresh")

    result = downloader.download(SONG, MEDIA)

    assert requests[0].headers["Range"] == f"bytes={len(b'ID3stale')}-"
    assert result.path.read_bytes() == b"ID3fresh"
    assert result.resumed is False
    assert not part.exists()


def test_server_ignoring_range_must_validate_the_restarted_body(tmp_path):
    partial = b"ID3still-valid"
    part = identity_part_path(tmp_path, SONG, "mp3")
    part.write_bytes(partial)
    downloader, _ = downloader_with_response(
        tmp_path, b"<html>expired</html>", content_type="audio/mpeg"
    )

    with pytest.raises(InvalidMediaError):
        downloader.download(SONG, MEDIA)

    assert part.read_bytes() == partial
    assert not (tmp_path / "Artist - Title.mp3").exists()


@pytest.mark.parametrize(
    ("status_code", "content_range"),
    [
        (416, "bytes */10"),
        (206, "bytes 0-4/10"),
        (206, "garbage"),
        (206, "bytes 10-14/100"),
        (206, "bytes 10-14/*"),
    ],
)
def test_invalid_resume_response_preserves_partial_file(
    tmp_path, status_code, content_range
):
    partial = b"ID3partial"
    part = identity_part_path(tmp_path, SONG, "mp3")
    part.write_bytes(partial)
    downloader, _ = downloader_with_response(
        tmp_path,
        b"-rest",
        status_code=status_code,
        headers={"Content-Range": content_range},
    )

    with pytest.raises(DownloadError):
        downloader.download(SONG, MEDIA)

    assert part.read_bytes() == partial


def test_http_error_does_not_create_partial_file(tmp_path):
    downloader, _ = downloader_with_response(tmp_path, status_code=503)

    with pytest.raises(DownloadError):
        downloader.download(SONG, MEDIA)

    assert not list(tmp_path.iterdir())


def test_stream_interruption_preserves_valid_partial_file(tmp_path):
    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "audio/mpeg"},
            stream=ChunkStream([b"ID3partial", httpx.ReadError("interrupted")]),
        )

    client = httpx.Client(transport=httpx.MockTransport(handle))

    with pytest.raises(DownloadError) as exc_info:
        Downloader(tmp_path, client=client).download(SONG, MEDIA)

    part = identity_part_path(tmp_path, SONG, "mp3")
    assert part.read_bytes() == b"ID3partial"
    assert isinstance(exc_info.value.__cause__, httpx.HTTPError)


def test_success_fsyncs_and_replaces_partial_file_atomically(tmp_path, monkeypatch):
    fsynced: list[int] = []
    replacements: list[tuple[Path, Path]] = []
    real_replace = Path.replace

    def record_replace(source: Path, target: Path) -> Path:
        replacements.append((source, target))
        return real_replace(source, target)

    monkeypatch.setattr(os, "fsync", fsynced.append)
    monkeypatch.setattr(Path, "replace", record_replace)
    downloader, _ = downloader_with_response(tmp_path)

    result = downloader.download(SONG, MEDIA)

    assert fsynced
    assert replacements == [
        (identity_part_path(tmp_path, SONG, "mp3"), tmp_path / "Artist - Title.mp3")
    ]
    assert result.path.read_bytes() == b"ID3audio"


def test_existing_file_is_not_overwritten_and_suffix_is_stable(tmp_path):
    existing = tmp_path / "Artist - Title.mp3"
    existing.write_bytes(b"old")
    downloader, _ = downloader_with_response(tmp_path)

    result = downloader.download(SONG, MEDIA)

    assert result.path.name == "Artist - Title [kw-123].mp3"
    assert existing.read_bytes() == b"old"
    assert result.path.read_bytes() == b"ID3audio"


def test_same_title_different_song_identity_does_not_reuse_partial(tmp_path):
    song_b = Song("kw", "456", SONG.title, SONG.artist, SONG.album)

    def interrupt(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "audio/mpeg"},
            stream=ChunkStream([b"ID3song-a", httpx.ReadError("interrupted")]),
        )

    first_client = httpx.Client(transport=httpx.MockTransport(interrupt))
    with pytest.raises(DownloadError):
        Downloader(tmp_path, client=first_client).download(SONG, MEDIA)

    song_a_part = identity_part_path(tmp_path, SONG, "mp3")
    assert song_a_part.read_bytes() == b"ID3song-a"
    requests: list[httpx.Request] = []

    def complete_b(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"Content-Type": "audio/mpeg"},
            content=b"ID3song-b",
        )

    second_client = httpx.Client(transport=httpx.MockTransport(complete_b))
    result = Downloader(tmp_path, client=second_client).download(song_b, MEDIA)

    assert "Range" not in requests[0].headers
    assert result.path.read_bytes() == b"ID3song-b"
    assert song_a_part.read_bytes() == b"ID3song-a"


def test_same_song_different_quality_does_not_reuse_partial(tmp_path):
    high_quality = ResolvedMedia("https://cdn.test/audio.mp3", "320k")
    low_quality = ResolvedMedia("https://cdn.test/audio.mp3", "128k")

    def interrupt(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "audio/mpeg"},
            stream=ChunkStream([b"ID3high", httpx.ReadError("interrupted")]),
        )

    with pytest.raises(DownloadError):
        Downloader(
            tmp_path,
            client=httpx.Client(transport=httpx.MockTransport(interrupt)),
        ).download(SONG, high_quality)

    high_quality_part = identity_part_path(tmp_path, SONG, "mp3", "320k")
    assert high_quality_part.read_bytes() == b"ID3high"
    requests: list[httpx.Request] = []

    def complete_low(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"Content-Type": "audio/mpeg"},
            content=b"ID3low",
        )

    result = Downloader(
        tmp_path,
        client=httpx.Client(transport=httpx.MockTransport(complete_low)),
    ).download(SONG, low_quality)

    assert "Range" not in requests[0].headers
    assert result.path.name == "Artist - Title.mp3"
    assert result.path.read_bytes() == b"ID3low"
    assert high_quality_part.read_bytes() == b"ID3high"


def test_identity_partial_is_found_after_base_completed_file_is_removed(tmp_path):
    completed = tmp_path / "Artist - Title.mp3"
    completed.write_bytes(b"old")

    def interrupt(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "audio/mpeg"},
            stream=ChunkStream([b"ID3partial", httpx.ReadError("interrupted")]),
        )

    first_client = httpx.Client(transport=httpx.MockTransport(interrupt))
    with pytest.raises(DownloadError):
        Downloader(tmp_path, client=first_client).download(SONG, MEDIA)

    part = identity_part_path(tmp_path, SONG, "mp3")
    assert part.read_bytes() == b"ID3partial"
    completed.unlink()
    requests: list[httpx.Request] = []

    def resume(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            206,
            headers={
                "Content-Type": "audio/mpeg",
                "Content-Range": "bytes 10-14/15",
            },
            content=b"-rest",
        )

    second_client = httpx.Client(transport=httpx.MockTransport(resume))
    result = Downloader(tmp_path, client=second_client).download(SONG, MEDIA)

    assert requests[0].headers["Range"] == "bytes=10-"
    assert result.path.name == "Artist - Title.mp3"
    assert result.path.read_bytes() == b"ID3partial-rest"


def test_downloader_rejects_encoded_new_response_before_writing(tmp_path):
    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "Content-Type": "audio/mpeg",
                "Content-Encoding": "gzip",
            },
            stream=ChunkStream([b"ID3audio"]),
        )

    client = httpx.Client(transport=httpx.MockTransport(handle))

    with pytest.raises(InvalidMediaError):
        Downloader(tmp_path, client=client).download(SONG, MEDIA)

    assert not list(tmp_path.iterdir())


def test_downloader_rejects_encoded_resume_response_and_preserves_partial(tmp_path):
    partial = b"ID3partial"
    part = identity_part_path(tmp_path, SONG, "mp3")
    part.write_bytes(partial)
    downloader, _ = downloader_with_response(
        tmp_path,
        b"-rest",
        status_code=206,
        headers={
            "Content-Encoding": "br",
            "Content-Range": "bytes 10-14/15",
        },
    )

    with pytest.raises(InvalidMediaError):
        downloader.download(SONG, MEDIA)

    assert part.read_bytes() == partial


@pytest.mark.parametrize(
    "payload",
    [
        b'{"error":"expired"}',
        b'\xef\xbb\xbf  {"error":"expired"}',
        b"  <html>expired</html>",
        b"<?xml version='1.0'?><error />",
    ],
)
def test_resume_rejects_disguised_error_page_without_changing_partial(
    tmp_path, payload
):
    partial = b"ID3partial"
    part = identity_part_path(tmp_path, SONG, "mp3")
    part.write_bytes(partial)
    end = len(partial) + len(payload) - 1
    downloader, _ = downloader_with_response(
        tmp_path,
        payload,
        status_code=206,
        headers={"Content-Range": f"bytes {len(partial)}-{end}/{end + 1}"},
    )

    with pytest.raises(InvalidMediaError):
        downloader.download(SONG, MEDIA)

    assert part.read_bytes() == partial


@pytest.mark.parametrize("payload", [b"{\xff", b"[\x00", b"<\x01"])
def test_resume_accepts_binary_continuation_with_json_or_markup_leading_byte(
    tmp_path, payload
):
    partial = b"ID3partial"
    part = identity_part_path(tmp_path, SONG, "mp3")
    part.write_bytes(partial)
    end = len(partial) + len(payload) - 1

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            206,
            headers={
                "Content-Type": "audio/mpeg",
                "Content-Range": f"bytes {len(partial)}-{end}/{end + 1}",
            },
            stream=ChunkStream([payload]),
        )

    client = httpx.Client(transport=httpx.MockTransport(handle))
    result = Downloader(tmp_path, client=client).download(SONG, MEDIA)

    assert result.path.read_bytes() == partial + payload


def test_resume_rejects_json_with_utf8_bom_split_across_chunks(tmp_path):
    partial = b"ID3partial"
    chunks = [b"\xef", b"\xbb", b"\xbf", b"  ", b'{"error":', b'"expired"}']
    payload = b"".join(chunks)
    part = identity_part_path(tmp_path, SONG, "mp3")
    part.write_bytes(partial)
    end = len(partial) + len(payload) - 1

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            206,
            headers={
                "Content-Type": "audio/mpeg",
                "Content-Range": f"bytes {len(partial)}-{end}/{end + 1}",
            },
            stream=ChunkStream(chunks),
        )

    client = httpx.Client(transport=httpx.MockTransport(handle))

    with pytest.raises(InvalidMediaError):
        Downloader(tmp_path, client=client).download(SONG, MEDIA)

    assert part.read_bytes() == partial


def test_resume_stops_sniffing_at_4096_bytes_and_writes_buffered_bytes_in_order(
    tmp_path, monkeypatch
):
    partial = b"ID3partial"
    buffered_whitespace = b" " * 4096
    trailing_whitespace = b" " * 904
    whitespace = buffered_whitespace + trailing_whitespace
    tail = b"{\xfftail"
    part = identity_part_path(tmp_path, SONG, "mp3")
    part.write_bytes(partial)
    opened_for_append = [False]
    real_open = Path.open

    def tracking_open(path: Path, mode: str = "r", *args, **kwargs):
        if path == part and mode == "ab":
            opened_for_append[0] = True
        return real_open(path, mode, *args, **kwargs)

    class ObservedStream(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield buffered_whitespace
            assert opened_for_append[0], "sniffing read beyond the 4096-byte limit"
            yield trailing_whitespace
            yield tail

    monkeypatch.setattr(Path, "open", tracking_open)
    response_size = len(whitespace) + len(tail)
    end = len(partial) + response_size - 1

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            206,
            headers={
                "Content-Type": "audio/mpeg",
                "Content-Range": f"bytes {len(partial)}-{end}/{end + 1}",
            },
            stream=ObservedStream(),
        )

    client = httpx.Client(transport=httpx.MockTransport(handle))
    result = Downloader(tmp_path, client=client).download(SONG, MEDIA)

    assert result.path.read_bytes() == partial + whitespace + tail


def test_symlink_partial_is_rejected_without_requesting_media(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside.part"
    outside.write_bytes(b"ID3outside")
    part = identity_part_path(tmp_path, SONG, "mp3")
    part.symlink_to(outside)

    def fail_request(_request: httpx.Request) -> httpx.Response:
        pytest.fail("unsafe partial must be rejected before the HTTP request")

    client = httpx.Client(transport=httpx.MockTransport(fail_request))
    try:
        with pytest.raises(DownloadError):
            Downloader(tmp_path, client=client).download(SONG, MEDIA)
    finally:
        part.unlink(missing_ok=True)
        outside.unlink(missing_ok=True)


def test_multiple_completed_collisions_use_incrementing_suffix(tmp_path):
    base = tmp_path / "Artist - Title.mp3"
    tagged = tmp_path / "Artist - Title [kw-123].mp3"
    base.write_bytes(b"base")
    tagged.write_bytes(b"tagged")
    downloader, _ = downloader_with_response(tmp_path)

    result = downloader.download(SONG, MEDIA)

    assert result.path.name == "Artist - Title [kw-123] (2).mp3"
    assert base.read_bytes() == b"base"
    assert tagged.read_bytes() == b"tagged"
