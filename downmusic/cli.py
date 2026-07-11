from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol

from .errors import DownmusicError
from .models import DownloadResult, Song


class CLIApplication(Protocol):
    source_priority: Sequence[str]

    def is_source_available(self, source: str) -> bool: ...

    def search(self, source: str, query: str) -> list[Song]: ...

    def download(self, song: Song) -> DownloadResult: ...


def run_cli(
    app: CLIApplication,
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], object] = print,
) -> int:
    output_fn("音乐下载器")
    while True:
        query = input_fn("请输入歌名（q 退出）：").strip()
        if query.casefold() == "q":
            return 0
        if not query:
            output_fn("歌名不能为空，请重新输入。")
            continue

        source_index = 0
        while True:
            source = app.source_priority[source_index]
            songs = _search_current_source(app, source, query, output_fn)
            _render_results(source, songs, output_fn)

            while True:
                command = input_fn("请选择（编号 / n / s / q）：").strip()
                normalized = command.casefold()
                if normalized == "q":
                    return 0
                if normalized == "s":
                    break
                if normalized == "n":
                    if source_index + 1 >= len(app.source_priority):
                        output_fn("没有更多已配置来源。")
                        continue
                    source_index += 1
                    break

                song = _selected_song(command, songs)
                if song is None:
                    output_fn("请输入有效编号，或输入 n / s / q。")
                    continue
                _download_song(app, song, output_fn)
                break

            if normalized == "n":
                continue
            break


def _search_current_source(
    app: CLIApplication,
    source: str,
    query: str,
    output_fn: Callable[[str], object],
) -> list[Song]:
    if not app.is_source_available(source):
        output_fn(f"来源 {source} 暂不可用，请稍后再试或输入 n 切换来源。")
        return []
    try:
        return app.search(source, query)
    except DownmusicError as exc:
        output_fn(f"来源 {source} 搜索失败：{exc}")
        return []


def _render_results(
    source: str,
    songs: Sequence[Song],
    output_fn: Callable[[str], object],
) -> None:
    if songs:
        output_fn(f"来源 {source} 的搜索结果：")
        for index, song in enumerate(songs, start=1):
            album = f"（{song.album}）" if song.album else ""
            output_fn(f"{index}. {song.title} - {song.artist}{album}")
    else:
        output_fn(f"来源 {source} 未找到结果。")
    output_fn("编号 / n / s / q")


def _selected_song(command: str, songs: Sequence[Song]) -> Song | None:
    try:
        index = int(command)
    except ValueError:
        return None
    if not 1 <= index <= len(songs):
        return None
    return songs[index - 1]


def _download_song(
    app: CLIApplication,
    song: Song,
    output_fn: Callable[[str], object],
) -> None:
    try:
        result = app.download(song)
    except DownmusicError as exc:
        output_fn(f"下载失败：{exc}")
        return

    resumed = "，已续传" if result.resumed else ""
    output_fn(f"下载完成：{result.path}（{result.size_bytes} 字节{resumed}）")
