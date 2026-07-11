from __future__ import annotations

from pathlib import Path

import httpx

from .app import MusicApplication
from .cache import TTLCache
from .cli import run_cli
from .config import load_config
from .downloader import Downloader
from .errors import ConfigError
from .providers import build_providers
from .rate_limit import SourceRateState
from .resolver import HuibqResolver


def main() -> int:
    try:
        config = load_config(Path("config.toml"))
    except ConfigError as exc:
        print(f"配置错误：{exc}")
        return 2

    with httpx.Client(
        follow_redirects=True,
        timeout=config.request_timeout_seconds,
    ) as client:
        rate_state = SourceRateState()
        app = MusicApplication(
            config=config,
            providers=build_providers(client),
            cache=TTLCache(config.search_cache_minutes * 60),
            rate_state=rate_state,
            resolver=HuibqResolver(client, config, rate_state),
            downloader=Downloader(config.download_dir, client=client),
        )
        return run_cli(app)


if __name__ == "__main__":
    raise SystemExit(main())
