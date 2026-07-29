import pytest

from downmusic.config import AppConfig, load_config
from downmusic.errors import ConfigError


def test_default_config_has_conservative_provider_order(tmp_path):
    config = load_config(tmp_path / "missing.toml", env={})
    assert config.source_priority == ("tx", "kw", "kg", "wy", "mg")
    assert config.preferred_quality == "320k"
    assert config.fallback_quality == "128k"
    assert config.request_interval_seconds == 3


def test_environment_overrides_request_key(tmp_path):
    config = load_config(tmp_path / "missing.toml", env={"HUIBQ_REQUEST_KEY": "changed"})
    assert config.request_key == "changed"


def test_file_values_override_defaults_before_environment(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        'source_priority = ["wy", "kw"]\n'
        'search_limit = 5\n'
        'request_key = "from-file"\n',
        encoding="utf-8",
    )

    config = load_config(path, env={"HUIBQ_REQUEST_KEY": "from-environment"})

    assert config.source_priority == ("wy", "kw")
    assert config.search_limit == 5
    assert config.request_key == "from-environment"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("search_limit", 0),
        ("request_interval_seconds", 0),
        ("request_timeout_seconds", -1),
        ("search_cache_minutes", 0),
    ],
)
def test_config_rejects_non_positive_limits_and_timeouts(field, value):
    values = {field: value}
    with pytest.raises(ConfigError):
        AppConfig(**values)


def test_config_rejects_request_interval_below_three_seconds():
    with pytest.raises(ConfigError, match="at least 3"):
        AppConfig(request_interval_seconds=2.9)


def test_config_rejects_unknown_provider():
    with pytest.raises(ConfigError):
        AppConfig(source_priority=("kw", "unknown"))


@pytest.mark.parametrize(
    ("preferred", "fallback"),
    [("320k", "320k"), ("unsupported", "128k"), ("320k", "unsupported")],
)
def test_config_rejects_non_distinct_or_unsupported_qualities(preferred, fallback):
    with pytest.raises(ConfigError):
        AppConfig(preferred_quality=preferred, fallback_quality=fallback)


def test_config_rejects_empty_request_key():
    with pytest.raises(ConfigError):
        AppConfig(request_key="  ")


def test_invalid_file_value_type_raises_config_error(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("source_priority = 42\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="invalid configuration"):
        load_config(path, env={})


@pytest.mark.parametrize(
    "values",
    [
        {"source_priority": 42},
        {"download_dir": 42},
        {"preferred_quality": []},
    ],
)
def test_direct_config_construction_wraps_invalid_types(values):
    with pytest.raises(ConfigError):
        AppConfig(**values)


@pytest.mark.parametrize(
    "field",
    [
        "request_interval_seconds",
        "request_timeout_seconds",
        "search_cache_minutes",
    ],
)
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_direct_config_rejects_non_finite_numeric_values(field, value):
    with pytest.raises(ConfigError, match=field):
        AppConfig(**{field: value})


@pytest.mark.parametrize(
    "field",
    [
        "request_interval_seconds",
        "request_timeout_seconds",
        "search_cache_minutes",
    ],
)
@pytest.mark.parametrize("toml_value", ["nan", "inf", "-inf"])
def test_toml_config_rejects_non_finite_numeric_values(tmp_path, field, toml_value):
    path = tmp_path / "config.toml"
    path.write_text(f"{field} = {toml_value}\n", encoding="utf-8")

    with pytest.raises(ConfigError, match=field):
        load_config(path, env={})
