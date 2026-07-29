import httpx
import pytest

from downmusic.errors import ProviderResponseError
from downmusic.models import Song
from downmusic.providers.tx import QQProvider


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_tx_uses_songmid_and_joins_multiple_artists():
    def handler(request):
        assert request.method == "GET"
        assert request.url == httpx.URL(
            "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"
            "?w=%E6%99%B4%E5%A4%A9&p=1&n=10&format=json"
        )
        assert request.headers["referer"] == "https://y.qq.com/"
        return httpx.Response(
            200,
            json={
                "data": {
                    "song": {
                        "list": [
                            {
                                "songmid": "0039MnYb0qxYhV",
                                "songname": "晴&amp;天",
                                "singer": [{"name": "周杰伦"}, {"name": "阿&amp;信"}],
                                "albumname": "叶&lt;惠&gt;美",
                            }
                        ]
                    }
                }
            },
        )

    songs = QQProvider(client_for(handler)).search("晴天", 10)

    assert songs == [Song("tx", "0039MnYb0qxYhV", "晴&天", "周杰伦 / 阿&信", "叶<惠>美")]


@pytest.mark.parametrize(("limit", "expected"), [(0, 1), (99, 50)])
def test_tx_clamps_limit(limit, expected):
    def handler(request):
        assert request.url.params["n"] == str(expected)
        return httpx.Response(200, json={"data": {"song": {"list": []}}})

    assert QQProvider(client_for(handler)).search("晴天", limit) == []


def test_tx_skips_missing_ids_and_malformed_items_but_keeps_valid_siblings():
    items = [
        1,
        {"title": "没有标识"},
        {
            "songmid": "MID",
            "songname": "有效",
            "singer": [{"name": "歌手"}],
            "albumname": "专辑",
        },
    ]
    response = {"data": {"song": {"list": items}}}
    client = client_for(lambda request: httpx.Response(200, json=response))

    assert QQProvider(client).search("有效", 10) == [Song("tx", "MID", "有效", "歌手", "专辑")]


def test_tx_truncates_results_when_upstream_ignores_limit():
    def handler(request):
        assert request.url.params["n"] == "1"
        return httpx.Response(
            200,
            json={
                "data": {"song": {"list": [{"songmid": "ONE"}, {"songmid": "TWO"}]}}
            },
        )

    assert [song.song_id for song in QQProvider(client_for(handler)).search("歌", 1)] == ["ONE"]


def test_tx_accepts_empty_result_list():
    response = {"data": {"song": {"list": []}}}
    client = client_for(lambda request: httpx.Response(200, json=response))
    assert QQProvider(client).search("不存在", 10) == []


def test_tx_rejects_malformed_top_level_json():
    client = client_for(lambda request: httpx.Response(200, text="not-json"))
    with pytest.raises(ProviderResponseError):
        QQProvider(client).search("晴天", 10)
