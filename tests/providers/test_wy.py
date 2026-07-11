import httpx
import pytest

from downmusic.errors import ProviderResponseError
from downmusic.models import Song
from downmusic.providers.wy import NeteaseProvider


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_wy_uses_numeric_song_id_and_joins_multiple_artists():
    def handler(request):
        assert request.method == "POST"
        assert request.url == httpx.URL("https://music.163.com/api/search/get/web")
        form = dict(httpx.QueryParams(request.content.decode()))
        assert form == {"s": "晴天", "type": "1", "limit": "10", "offset": "0"}
        assert request.headers["referer"] == "https://music.163.com/"
        return httpx.Response(
            200,
            json={
                "result": {
                    "songs": [
                        {
                            "id": 186016,
                            "name": "晴&amp;天",
                            "artists": [{"name": "周杰伦"}, {"name": "阿&amp;信"}],
                            "album": {"name": "叶&lt;惠&gt;美"},
                        }
                    ]
                }
            },
        )

    songs = NeteaseProvider(client_for(handler)).search("晴天", 10)

    assert songs == [Song("wy", "186016", "晴&天", "周杰伦 / 阿&信", "叶<惠>美")]


@pytest.mark.parametrize(("limit", "expected"), [(0, "1"), (99, "50")])
def test_wy_clamps_limit(limit, expected):
    def handler(request):
        form = dict(httpx.QueryParams(request.content.decode()))
        assert form["limit"] == expected
        return httpx.Response(200, json={"result": {"songs": []}})

    assert NeteaseProvider(client_for(handler)).search("晴天", limit) == []


def test_wy_skips_missing_ids_and_malformed_items_but_keeps_valid_siblings():
    items = [
        None,
        {"name": "没有标识"},
        {"id": 7, "name": "有效", "artists": [{"name": "歌手"}], "album": {"name": "专辑"}},
    ]
    client = client_for(lambda request: httpx.Response(200, json={"result": {"songs": items}}))

    assert NeteaseProvider(client).search("有效", 10) == [Song("wy", "7", "有效", "歌手", "专辑")]


def test_wy_skips_non_decimal_ids():
    items = [
        {"id": "MID", "name": "字母"},
        {"id": "-1", "name": "负数"},
        {"id": "7", "name": "有效"},
    ]
    client = client_for(lambda request: httpx.Response(200, json={"result": {"songs": items}}))

    assert NeteaseProvider(client).search("有效", 10) == [Song("wy", "7", "有效", "", "")]


def test_wy_truncates_results_when_upstream_ignores_limit():
    def handler(request):
        form = dict(httpx.QueryParams(request.content.decode()))
        assert form["limit"] == "1"
        return httpx.Response(
            200,
            json={"result": {"songs": [{"id": 1}, {"id": 2}]}},
        )

    assert [song.song_id for song in NeteaseProvider(client_for(handler)).search("歌", 1)] == ["1"]


def test_wy_accepts_empty_result_list():
    client = client_for(lambda request: httpx.Response(200, json={"result": {"songs": []}}))
    assert NeteaseProvider(client).search("不存在", 10) == []


def test_wy_rejects_malformed_top_level_json():
    client = client_for(lambda request: httpx.Response(200, text="not-json"))
    with pytest.raises(ProviderResponseError):
        NeteaseProvider(client).search("晴天", 10)
