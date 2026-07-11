import pytest

from downmusic.providers.base import song_id


@pytest.mark.parametrize("value", [True, [], {"id": "broken"}])
def test_song_id_rejects_non_scalar_and_boolean_values(value):
    assert song_id(value) is None


@pytest.mark.parametrize(("value", "expected"), [(186016, "186016"), ("  MID  ", "MID")])
def test_song_id_accepts_integer_and_non_empty_string_values(value, expected):
    assert song_id(value) == expected
