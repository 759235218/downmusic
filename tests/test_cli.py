from pathlib import Path
from types import SimpleNamespace

import pytest

from downmusic.cli import run_cli
from downmusic.errors import ConfigError, ProviderError
from downmusic.models import DownloadResult, Song


class FakeApp:
    def __init__(self):
        self.source_priority = ("kw", "kg")
        self.providers = {
            "kw": [Song("kw", "1", "晴天", "周杰伦", "叶惠美")],
            "kg": [Song("kg", "2", "晴天", "周杰伦", "叶惠美")],
        }
        self.output = []
        self.queries = []
        self.searched = []
        self.downloaded = []
        self.unavailable = set()
        self.search_error = None
        self.download_error = None

    def is_source_available(self, source):
        return source not in self.unavailable

    def search(self, source, query):
        self.searched.append(source)
        self.queries.append(query)
        if self.search_error is not None:
            raise self.search_error
        return self.providers[source]

    def download(self, song):
        self.downloaded.append(song)
        if self.download_error is not None:
            raise self.download_error
        return DownloadResult(Path("downloads") / f"{song.title}.mp3", 2048)


@pytest.fixture
def fake_app():
    return FakeApp()


def run_with(fake_app, values):
    inputs = iter(values)
    return run_cli(
        fake_app,
        input_fn=lambda _prompt: next(inputs),
        output_fn=fake_app.output.append,
    )


def test_number_selects_song_and_downloads_it_then_returns_to_query(fake_app):
    code = run_with(fake_app, ["晴天 周杰伦", "1", "q"])

    assert code == 0
    assert fake_app.downloaded == [fake_app.providers["kw"][0]]
    assert any("下载完成" in line for line in fake_app.output)


def test_n_searches_next_configured_provider_only_after_command(fake_app):
    run_with(fake_app, ["晴天", "n", "q"])

    assert fake_app.searched == ["kw", "kg"]


def test_s_returns_to_query_prompt(fake_app):
    run_with(fake_app, ["晴天", "s", "稻香", "q"])

    assert fake_app.queries == ["晴天", "稻香"]


def test_invalid_number_keeps_current_results(fake_app):
    run_with(fake_app, ["晴天", "0", "3", "abc", "q"])

    errors = [line for line in fake_app.output if "请输入有效编号" in line]
    assert len(errors) == 3
    assert fake_app.searched == ["kw"]
    assert fake_app.downloaded == []


def test_empty_query_is_rejected_without_search(fake_app):
    run_with(fake_app, ["   ", "q"])

    assert fake_app.searched == []
    assert any("歌名不能为空" in line for line in fake_app.output)


def test_unavailable_provider_is_reported_and_n_moves_to_next(fake_app):
    fake_app.unavailable.add("kw")

    run_with(fake_app, ["晴天", "n", "q"])

    assert fake_app.searched == ["kg"]
    assert any("来源 kw 暂不可用" in line for line in fake_app.output)
    assert not any("来源 kw 未找到结果" in line for line in fake_app.output)


def test_no_results_does_not_search_next_provider_automatically(fake_app):
    fake_app.providers["kw"] = []

    run_with(fake_app, ["晴天", "q"])

    assert fake_app.searched == ["kw"]
    assert any("未找到结果" in line for line in fake_app.output)


def test_q_at_query_prompt_exits_without_search(fake_app):
    assert run_with(fake_app, ["q"]) == 0
    assert fake_app.searched == []


def test_q_at_result_prompt_exits(fake_app):
    assert run_with(fake_app, ["晴天", "q"]) == 0
    assert fake_app.searched == ["kw"]


@pytest.mark.parametrize(
    ("error", "expected_code", "message"),
    [(EOFError(), 0, "输入已结束"), (KeyboardInterrupt(), 130, "操作已取消")],
)
def test_query_prompt_handles_terminal_signals_quietly(
    fake_app, error, expected_code, message
):
    def interrupt(_prompt):
        raise error

    code = run_cli(fake_app, input_fn=interrupt, output_fn=fake_app.output.append)

    assert code == expected_code
    assert any(message in line for line in fake_app.output)


@pytest.mark.parametrize(
    ("error", "expected_code", "message"),
    [(EOFError(), 0, "输入已结束"), (KeyboardInterrupt(), 130, "操作已取消")],
)
def test_result_prompt_handles_terminal_signals_quietly(
    fake_app, error, expected_code, message
):
    calls = iter(["晴天"])

    def interrupt(_prompt):
        try:
            return next(calls)
        except StopIteration:
            raise error

    code = run_cli(fake_app, input_fn=interrupt, output_fn=fake_app.output.append)

    assert code == expected_code
    assert any(message in line for line in fake_app.output)


@pytest.mark.parametrize("stage", ["search", "download"])
def test_keyboard_interrupt_during_app_operation_uses_outer_terminal_boundary(
    fake_app, stage
):
    def interrupt(*_args):
        raise KeyboardInterrupt

    if stage == "search":
        fake_app.search = interrupt
        inputs = ["晴天"]
    else:
        fake_app.download = interrupt
        inputs = ["晴天", "1"]

    code = run_with(fake_app, inputs)

    assert code == 130
    assert any("操作已取消" in line for line in fake_app.output)


def test_empty_source_priority_returns_nonzero_with_chinese_error(fake_app):
    fake_app.source_priority = ()

    code = run_with(fake_app, [])

    assert code != 0
    assert any("未配置" in line and "来源" in line for line in fake_app.output)


def test_search_error_is_printed_in_readable_chinese(fake_app):
    fake_app.search_error = ProviderError("network broke")

    run_with(fake_app, ["晴天", "q"])

    assert any("搜索失败" in line and "network broke" in line for line in fake_app.output)
    assert not any("未找到结果" in line for line in fake_app.output)
    assert any("编号 / n / s / q" in line for line in fake_app.output)


def test_results_show_index_metadata_and_exact_controls(fake_app):
    run_with(fake_app, ["晴天", "q"])

    rendered = "\n".join(fake_app.output)
    assert "1. 晴天 - 周杰伦（叶惠美）" in rendered
    assert "编号 / n / s / q" in rendered


def test_download_error_is_printed_and_returns_to_query(fake_app):
    fake_app.download_error = ProviderError("cannot download")

    code = run_with(fake_app, ["晴天", "1", "q"])

    assert code == 0
    assert any("下载失败" in line and "cannot download" in line for line in fake_app.output)


def patch_entrypoint(monkeypatch, run_cli_result):
    import downmusic.__main__ as entrypoint

    records = {}
    client = SimpleNamespace()
    state = SimpleNamespace()
    config = SimpleNamespace(
        search_cache_minutes=10,
        download_dir=Path("downloads"),
        request_timeout_seconds=6.5,
    )

    class ClientContext:
        def __init__(self, **kwargs):
            records["client_kwargs"] = kwargs

        def __enter__(self):
            return client

        def __exit__(self, *_args):
            records.setdefault("client_exits", []).append(_args)
            return None

    monkeypatch.setattr(entrypoint.httpx, "Client", ClientContext)
    monkeypatch.setattr(entrypoint, "load_config", lambda _path: config)
    monkeypatch.setattr(entrypoint, "SourceRateState", lambda: state)
    monkeypatch.setattr(
        entrypoint,
        "build_providers",
        lambda actual_client: records.setdefault("provider_client", actual_client) or {},
    )
    monkeypatch.setattr(
        entrypoint,
        "HuibqResolver",
        lambda actual_client, actual_config, actual_state: records.setdefault(
            "resolver", (actual_client, actual_config, actual_state)
        ),
    )
    monkeypatch.setattr(
        entrypoint,
        "Downloader",
        lambda download_dir, *, client: records.setdefault(
            "downloader", (download_dir, client)
        ),
    )
    monkeypatch.setattr(
        entrypoint,
        "MusicApplication",
        lambda **kwargs: records.setdefault("app_kwargs", kwargs),
    )
    monkeypatch.setattr(entrypoint, "run_cli", run_cli_result)
    return entrypoint, records, client, state, config


def test_main_assembles_one_shared_http_client_and_rate_state(monkeypatch):
    entrypoint, records, client, state, config = patch_entrypoint(
        monkeypatch, lambda _app: 17
    )

    assert entrypoint.main() == 17
    assert records["client_kwargs"] == {
        "follow_redirects": True,
        "timeout": 6.5,
    }
    assert records["provider_client"] is client
    assert records["resolver"] == (client, config, state)
    assert records["downloader"] == (Path("downloads"), client)
    assert records["app_kwargs"]["rate_state"] is state
    assert records["client_exits"] == [(None, None, None)]


def test_main_closes_shared_http_client_when_cli_raises(monkeypatch):
    def fail(_app):
        raise RuntimeError("cli failed")

    entrypoint, records, _client, _state, _config = patch_entrypoint(
        monkeypatch, fail
    )

    with pytest.raises(RuntimeError, match="cli failed"):
        entrypoint.main()

    assert len(records["client_exits"]) == 1
    exception_type, exception, traceback = records["client_exits"][0]
    assert exception_type is RuntimeError
    assert str(exception) == "cli failed"
    assert traceback is not None


def test_main_prints_chinese_configuration_error(monkeypatch, capsys):
    import downmusic.__main__ as entrypoint

    def fail(_path):
        raise ConfigError("bad value")

    monkeypatch.setattr(entrypoint, "load_config", fail)

    assert entrypoint.main() == 2
    assert capsys.readouterr().out == "配置错误：bad value\n"
