from __future__ import annotations

import math
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ConfigError

SUPPORTED_SOURCES = frozenset({"kw", "kg", "tx", "wy", "mg"})
SUPPORTED_QUALITIES = frozenset({"128k", "320k", "flac"})


@dataclass(frozen=True)
class AppConfig:
    source_priority: tuple[str, ...] = ("kw", "kg", "tx", "wy", "mg")
    search_limit: int = 10
    preferred_quality: str = "320k"
    fallback_quality: str = "128k"
    download_dir: Path = Path("downloads")
    request_interval_seconds: float = 3
    request_timeout_seconds: float = 15
    search_cache_minutes: float = 10
    request_key: str = "share-v3"

    def __post_init__(self) -> None:
        try:
            source_priority = tuple(self.source_priority)
            object.__setattr__(self, "source_priority", source_priority)
            object.__setattr__(self, "download_dir", Path(self.download_dir))

            if not source_priority:
                raise ConfigError("source_priority must not be empty")
            unknown_sources = set(source_priority) - SUPPORTED_SOURCES
            if unknown_sources:
                names = ", ".join(sorted(unknown_sources))
                raise ConfigError(f"unsupported source provider(s): {names}")
            if len(source_priority) != len(set(source_priority)):
                raise ConfigError("source_priority must not contain duplicates")

            if not isinstance(self.search_limit, int) or isinstance(self.search_limit, bool):
                raise ConfigError("search_limit must be a positive integer")
            if self.search_limit <= 0:
                raise ConfigError("search_limit must be positive")

            request_interval = self.request_interval_seconds
            if (
                isinstance(request_interval, bool)
                or not isinstance(request_interval, (int, float))
                or not math.isfinite(request_interval)
                or request_interval < 3
            ):
                raise ConfigError(
                    "request_interval_seconds must be finite and at least 3"
                )

            for name in ("request_timeout_seconds", "search_cache_minutes"):
                value = getattr(self, name)
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or value <= 0
                ):
                    raise ConfigError(f"{name} must be a finite positive number")

            for name in ("preferred_quality", "fallback_quality"):
                value = getattr(self, name)
                if value not in SUPPORTED_QUALITIES:
                    raise ConfigError(f"unsupported {name}: {value!r}")
            if self.preferred_quality == self.fallback_quality:
                raise ConfigError("preferred_quality and fallback_quality must be distinct")

            if not isinstance(self.request_key, str) or not self.request_key.strip():
                raise ConfigError("request_key must not be empty")
        except ConfigError:
            raise
        except (TypeError, ValueError, OverflowError) as exc:
            raise ConfigError(f"invalid configuration: {exc}") from exc


def load_config(
    path: str | os.PathLike[str],
    env: Mapping[str, str] | None = None,
) -> AppConfig:
    values: dict[str, Any] = {}
    config_path = Path(path)

    if config_path.exists():
        try:
            with config_path.open("rb") as config_file:
                loaded = tomllib.load(config_file)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"could not read configuration {config_path}: {exc}") from exc
        values.update(loaded)

    environment = os.environ if env is None else env
    if "HUIBQ_REQUEST_KEY" in environment:
        values["request_key"] = environment["HUIBQ_REQUEST_KEY"]

    try:
        if "source_priority" in values:
            values["source_priority"] = tuple(values["source_priority"])
        if "download_dir" in values:
            values["download_dir"] = Path(values["download_dir"])
        return AppConfig(**values)
    except (TypeError, ValueError) as exc:
        if isinstance(exc, ConfigError):
            raise
        raise ConfigError(f"invalid configuration: {exc}") from exc
