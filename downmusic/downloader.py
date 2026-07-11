from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterator
from itertools import chain
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx

from .errors import DownloadError, InvalidMediaError
from .models import DownloadResult, ResolvedMedia, Song


_MAX_FILENAME_LENGTH = 180
_SIGNATURE_LENGTH = 12
_CONTINUATION_SNIFF_LIMIT = 4096
_ASCII_WHITESPACE = b" \t\r\n\f\v"
_UTF8_BOM = b"\xef\xbb\xbf"
_INVALID_FILENAME_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WINDOWS_NAMES = re.compile(
    r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$", re.IGNORECASE
)
_CONTENT_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$")

_CONTENT_TYPE_EXTENSIONS = {
    "audio/flac": "flac",
    "audio/mp4": "m4a",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "audio/wave": "wav",
    "audio/x-flac": "flac",
    "audio/x-m4a": "m4a",
    "audio/x-mpeg": "mp3",
    "audio/x-wav": "wav",
    "application/ogg": "ogg",
    "video/mp4": "mp4",
}
_URL_EXTENSIONS = {
    ".flac": "flac",
    ".m4a": "m4a",
    ".mp3": "mp3",
    ".mp4": "mp4",
    ".oga": "ogg",
    ".ogg": "ogg",
    ".wav": "wav",
}
_SUPPORTED_EXTENSIONS = ("mp3", "flac", "ogg", "m4a", "mp4", "wav")


def _io_path(path: Path) -> Path:
    """Use Windows extended paths only where ordinary paths exceed MAX_PATH."""
    absolute = str(path.absolute())
    if os.name != "nt" or absolute.startswith("\\\\?\\") or len(absolute) < 248:
        return path
    if absolute.startswith("\\\\"):
        return Path(f"\\\\?\\UNC\\{absolute.lstrip('\\')}")
    return Path(f"\\\\?\\{absolute}")


def sanitize_filename(name: str, *, max_length: int = _MAX_FILENAME_LENGTH) -> str:
    """Return a single Windows-safe filename component."""
    sanitized = _INVALID_FILENAME_CHARACTERS.sub("_", str(name)).rstrip(" .")
    if not sanitized:
        sanitized = "_"
    sanitized = sanitized[:max_length].rstrip(" .")
    if _RESERVED_WINDOWS_NAMES.fullmatch(sanitized):
        sanitized = f"_{sanitized}"[:max_length]
    return sanitized or "_"


def detect_audio_type(header: bytes) -> str | None:
    """Identify a supported audio container from its leading bytes."""
    if header.startswith(b"ID3"):
        return "mp3"
    if len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0:
        return "mp3"
    if header.startswith(b"fLaC"):
        return "flac"
    if header.startswith(b"OggS"):
        return "ogg"
    if len(header) >= 8 and header[4:8] == b"ftyp":
        return "m4a"
    if len(header) >= 12 and header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return "wav"
    return None


class Downloader:
    def __init__(self, download_dir: str | Path, *, client: httpx.Client | None = None):
        self.download_dir = Path(download_dir)
        self.client = client or httpx.Client(follow_redirects=True)

    def download(self, song: Song, media: ResolvedMedia) -> DownloadResult:
        root = self._prepare_download_directory()
        url_extension = self._extension_from_url(media.url)
        discovered = self._find_partial(
            root,
            song,
            media.quality,
            preferred=url_extension,
        )
        if discovered is not None:
            provisional_part = discovered
        else:
            provisional_part = (
                self._partial_path(root, song, media.quality, url_extension)
                if url_extension is not None
                else None
            )
        resume_offset = self._resume_offset(provisional_part)
        request_headers = {"Accept-Encoding": "identity"}
        if resume_offset:
            request_headers["Range"] = f"bytes={resume_offset}-"

        try:
            with self.client.stream(
                "GET", media.url, headers=request_headers
            ) as response:
                self._validate_content_encoding(
                    response.headers.get("Content-Encoding", "")
                )
                append, expected_length = self._validate_response(
                    response, resume_offset
                )
                content_extension = self._extension_from_content_type(
                    response.headers.get("Content-Type", "")
                )
                existing_header = (
                    self._read_header(provisional_part)
                    if append and provisional_part is not None
                    else b""
                )
                chunks = response.iter_bytes()
                if append:
                    signature = detect_audio_type(existing_header)
                    if signature is None:
                        raise InvalidMediaError(
                            "Partial file does not contain recognized audio"
                        )
                    buffered_chunks, chunks = self._validate_continuation(chunks)
                else:
                    signature, buffered_chunks = self._validate_signature(b"", chunks)
                extension = content_extension or url_extension or signature
                destination = self._select_destination(root, song, extension)
                part = (
                    provisional_part
                    if append and provisional_part is not None
                    else self._partial_path(root, song, media.quality, extension)
                )
                self._assert_safe_child(root, part)
                response_bytes = self._write_stream(
                    part,
                    chunks,
                    buffered_chunks,
                    append=append,
                )
                if expected_length is not None and response_bytes != expected_length:
                    if append:
                        self._truncate(part, resume_offset)
                    raise DownloadError(
                        "Partial response length does not match Content-Range"
                    )
                if append and response_bytes == 0:
                    raise InvalidMediaError("Media response was empty")
                self._assert_safe_child(root, destination)
                if _io_path(destination).exists():
                    raise DownloadError(f"Refusing to overwrite {destination.name}")
                size = _io_path(part).stat().st_size
                _io_path(part).replace(_io_path(destination))
                return DownloadResult(
                    path=destination,
                    size_bytes=size,
                    resumed=append,
                )
        except (DownloadError, InvalidMediaError):
            raise
        except httpx.HTTPError as exc:
            raise DownloadError("Media download was interrupted") from exc
        except OSError as exc:
            raise DownloadError("Could not write downloaded media") from exc

    def _prepare_download_directory(self) -> Path:
        try:
            self.download_dir.mkdir(parents=True, exist_ok=True)
            if not self.download_dir.is_dir():
                raise DownloadError("Download path is not a directory")
            return self.download_dir.resolve()
        except OSError as exc:
            raise DownloadError("Could not prepare download directory") from exc

    @staticmethod
    def _validate_content_encoding(content_encoding: str) -> None:
        encoding = content_encoding.strip().lower()
        if encoding and encoding != "identity":
            raise InvalidMediaError(
                f"Response used unsupported content encoding {encoding}"
            )

    @staticmethod
    def _extension_from_content_type(content_type: str) -> str | None:
        media_type = content_type.partition(";")[0].strip().lower()
        if (
            media_type.startswith("text/")
            or media_type.endswith("+json")
            or media_type.endswith("+xml")
            or media_type
            in {
                "application/json",
                "application/xml",
                "application/xhtml+xml",
            }
        ):
            raise InvalidMediaError(f"Response declared non-audio type {media_type}")
        return _CONTENT_TYPE_EXTENSIONS.get(media_type)

    @staticmethod
    def _extension_from_url(url: str) -> str | None:
        try:
            suffix = Path(unquote(urlsplit(url).path)).suffix.lower()
        except ValueError:
            return None
        return _URL_EXTENSIONS.get(suffix)

    @staticmethod
    def _validate_response(
        response: httpx.Response, resume_offset: int
    ) -> tuple[bool, int | None]:
        status = response.status_code
        if resume_offset:
            if status == 200:
                return False, None
            if status != 206:
                raise DownloadError(f"Resume request returned HTTP {status}")
            value = response.headers.get("Content-Range", "")
            match = _CONTENT_RANGE.fullmatch(value)
            if match is None:
                raise DownloadError("Resume response has invalid Content-Range")
            start, end = int(match.group(1)), int(match.group(2))
            total_text = match.group(3)
            if start != resume_offset or end < start:
                raise DownloadError("Resume response has wrong byte range")
            if total_text == "*" or int(total_text) != end + 1:
                raise DownloadError("Resume response has invalid total length")
            return True, end - start + 1
        if status != 200:
            raise DownloadError(f"Download returned HTTP {status}")
        return False, None

    @staticmethod
    def _validate_signature(
        existing_header: bytes, chunks: Iterator[bytes]
    ) -> tuple[str, list[bytes]]:
        sample = existing_header[:_SIGNATURE_LENGTH]
        buffered: list[bytes] = []
        signature = detect_audio_type(sample)
        while signature is None and len(sample) < _SIGNATURE_LENGTH:
            try:
                chunk = next(chunks)
            except StopIteration:
                break
            if not chunk:
                continue
            buffered.append(chunk)
            needed = _SIGNATURE_LENGTH - len(sample)
            sample += chunk[:needed]
            signature = detect_audio_type(sample)
        if signature is None:
            raise InvalidMediaError("Response does not contain recognized audio")
        return signature, buffered

    @staticmethod
    def _validate_continuation(
        chunks: Iterator[bytes],
    ) -> tuple[list[bytes], Iterator[bytes]]:
        buffered: list[bytes] = []
        sample = bytearray()
        received_bytes = False

        def add_to_sample(chunk: bytes) -> None:
            nonlocal received_bytes
            if not chunk:
                return
            received_bytes = True
            remaining = _CONTINUATION_SNIFF_LIMIT - len(sample)
            if remaining > 0:
                sample.extend(chunk[:remaining])

        while True:
            verdict = Downloader._classify_continuation(bytes(sample))
            if verdict == "reject":
                raise InvalidMediaError(
                    "Partial response contained a text error page"
                )
            if verdict == "allow" or len(sample) >= _CONTINUATION_SNIFF_LIMIT:
                return buffered, chunks
            try:
                chunk = next(chunks)
            except StopIteration:
                if not received_bytes:
                    raise InvalidMediaError("Media response was empty") from None
                return buffered, chunks
            if not chunk:
                continue
            remaining = _CONTINUATION_SNIFF_LIMIT - len(sample)
            buffered.append(chunk[:remaining])
            add_to_sample(chunk[:remaining])
            if len(chunk) > remaining:
                chunks = chain((chunk[remaining:],), chunks)

    @staticmethod
    def _classify_continuation(sample: bytes) -> str:
        normalized = sample.lstrip(_ASCII_WHITESPACE)
        if not normalized:
            return "need_more"
        if len(normalized) < len(_UTF8_BOM) and _UTF8_BOM.startswith(normalized):
            return "need_more"
        if normalized.startswith(_UTF8_BOM):
            normalized = normalized[len(_UTF8_BOM) :].lstrip(_ASCII_WHITESPACE)
            if not normalized:
                return "need_more"

        if normalized.startswith(b"<"):
            lowered = normalized.lower()
            markers = (
                (b"<!doctype html", _ASCII_WHITESPACE + b">"),
                (b"<html", _ASCII_WHITESPACE + b">"),
                (b"<?xml", _ASCII_WHITESPACE + b"?"),
            )
            for marker, boundaries in markers:
                if marker.startswith(lowered):
                    return "need_more"
                if lowered.startswith(marker):
                    if len(lowered) == len(marker):
                        return "need_more"
                    return "reject" if lowered[len(marker)] in boundaries else "allow"
            return "allow"

        if normalized[:1] not in {b"{", b"["}:
            return "allow"
        try:
            decoded = normalized.decode("utf-8")
        except UnicodeDecodeError as exc:
            return "need_more" if exc.reason == "unexpected end of data" else "allow"
        try:
            value = json.loads(decoded)
        except (json.JSONDecodeError, RecursionError):
            return "need_more"
        return "reject" if isinstance(value, (dict, list)) else "allow"

    @staticmethod
    def _write_stream(
        part: Path,
        chunks: Iterator[bytes],
        buffered_chunks: list[bytes],
        *,
        append: bool,
    ) -> int:
        mode = "ab" if append else "wb"
        written = 0
        with _io_path(part).open(mode) as target:
            for chunk in chain(buffered_chunks, chunks):
                if chunk:
                    target.write(chunk)
                    written += len(chunk)
            target.flush()
            os.fsync(target.fileno())
        return written

    @staticmethod
    def _read_header(path: Path | None) -> bytes:
        if path is None:
            return b""
        with _io_path(path).open("rb") as partial:
            return partial.read(_SIGNATURE_LENGTH)

    @staticmethod
    def _truncate(path: Path, size: int) -> None:
        with _io_path(path).open("r+b") as partial:
            partial.truncate(size)
            partial.flush()
            os.fsync(partial.fileno())

    @staticmethod
    def _resume_offset(part: Path | None) -> int:
        if part is None or not _io_path(part).exists():
            return 0
        if _io_path(part).is_symlink() or not _io_path(part).is_file():
            raise DownloadError("Partial download path is unsafe")
        return _io_path(part).stat().st_size

    def _select_destination(self, root: Path, song: Song, extension: str) -> Path:
        stem = sanitize_filename(f"{song.artist} - {song.title}")
        first = root / self._bounded_name(stem, extension)
        self._assert_safe_child(root, first)
        if not _io_path(first).exists():
            return first

        stable_tag = sanitize_filename(f"{song.source}-{song.song_id}", max_length=64)
        tagged = root / self._bounded_name(stem, extension, tag=stable_tag)
        self._assert_safe_child(root, tagged)
        if not _io_path(tagged).exists():
            return tagged

        counter = 2
        while True:
            candidate = root / self._bounded_name(
                stem, extension, tag=stable_tag, counter=counter
            )
            self._assert_safe_child(root, candidate)
            if not _io_path(candidate).exists():
                return candidate
            counter += 1

    def _find_partial(
        self,
        root: Path,
        song: Song,
        quality: str,
        *,
        preferred: str | None,
    ) -> Path | None:
        extensions = ([preferred] if preferred is not None else []) + [
            extension
            for extension in _SUPPORTED_EXTENSIONS
            if extension != preferred
        ]
        for extension in extensions:
            part = self._partial_path(root, song, quality, extension)
            if _io_path(part).exists():
                self._assert_safe_child(root, part)
                return part
        return None

    def _partial_path(
        self,
        root: Path,
        song: Song,
        quality: str,
        extension: str,
    ) -> Path:
        raw_identity = f"{song.source}\0{song.song_id}\0{quality}"
        digest = hashlib.sha256(raw_identity.encode("utf-8")).hexdigest()[:8]
        label = sanitize_filename(
            f"{song.source}-{song.song_id}-{quality}", max_length=48
        )
        identity = f"{label}-{digest}"
        stem = sanitize_filename(f"{song.artist} - {song.title}")
        part = root / self._bounded_name(
            stem, extension, tag=identity, trailer=".part"
        )
        self._assert_safe_child(root, part)
        return part

    @staticmethod
    def _bounded_name(
        stem: str,
        extension: str,
        *,
        tag: str | None = None,
        counter: int | None = None,
        trailer: str = "",
    ) -> str:
        suffix = f" [{tag}]" if tag is not None else ""
        if counter is not None:
            suffix += f" ({counter})"
        dotted_extension = f".{extension}"
        available = (
            _MAX_FILENAME_LENGTH - len(suffix) - len(dotted_extension) - len(trailer)
        )
        bounded_stem = stem[: max(1, available)].rstrip(" .") or "_"
        return f"{bounded_stem}{suffix}{dotted_extension}{trailer}"

    @staticmethod
    def _assert_safe_child(root: Path, path: Path) -> None:
        if path.parent.resolve() != root or _io_path(path).is_symlink():
            raise DownloadError("Download path escapes configured directory")
