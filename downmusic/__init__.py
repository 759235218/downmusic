"""Core interfaces for the downmusic application."""

from .config import AppConfig, load_config
from .models import DownloadResult, ResolvedMedia, Song

__all__ = [
    "AppConfig",
    "DownloadResult",
    "ResolvedMedia",
    "Song",
    "load_config",
]

__version__ = "0.1.0"
