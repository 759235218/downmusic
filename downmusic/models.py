from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Song:
    source: str
    song_id: str
    title: str
    artist: str
    album: str


@dataclass(frozen=True)
class ResolvedMedia:
    url: str
    quality: str


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    size_bytes: int
    resumed: bool = False
