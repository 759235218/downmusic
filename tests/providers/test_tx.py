import json

import httpx
import pytest

from downmusic.errors import ProviderResponseError
from downmusic.models import Song
from downmusic.providers.tx import QQProvider


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_tx_uses_songmid_and_joins_multiple_artists():
    def handler(request):
        assert request.method == "POST"
        assert request.url == httpx.URL("https://u.y.qq.com/cgi-bin/musicu.fcg")
        body = json.loads(request.content)
        assert body["comm"] == {"ct": "24", "cv": "0"}
        assert body["req_1"]["module"] == "music.search.SearchCgiService"
        assert body["req_1"]["method"] == "DoSearchForQQMusicDesktop"
        assert body["req_1"]["param"] == {
            "query": "晴天",
            "page_num": 1,
            "num_per_page": 10,
            "search_type": 0,
        }
        assert request.headers["referer"] == "https://y.qq.com/"
        return httpx.Response(
            200,
            json={
                "req_1": {
                    "data": {
                        "body": {
                            "song": {
                                "list": [
                                    {
                                        "mid": "0039MnYb0qxYhV",
                                        "title": "晴&amp;天",
                                        "singer": [{"name": "周杰伦"}, {"name": "阿&amp;信"}],
                                        "album": {"name": "叶&lt;惠&gt;美"},
                                    }
                                ]
                            }
                        }
                    }
                }
            },
        )

    songs = QQProvider(client_for(handler)).search("晴天", 10)

    assert songs == [Song("tx", "0039MnYb0qxYhV", "晴&天", "周杰伦 / 阿&信", "叶<惠>美")]


@pytest.mark.parametrize(("limit", "expected"), [(0, 1), (99, 50)])
def test_tx_clamps_limit(limit, expected):
    def handler(request):
        assert json.loads(request.content)["req_1"]["param"]["num_per_page"] == expected
        return httpx.Response(200, json={"req_1": {"data": {"body": {"song": {"list": []}}}}})

    assert QQProvider(client_for(handler)).search("晴天", limit) == []


def test_tx_skips_missing_ids_and_malformed_items_but_keeps_valid_siblings():
    items = [
        1,
        {"title": "没有标识"},
        {"mid": "MID", "title": "有效", "singer": [{"name": "歌手"}], "album": {"name": "专辑"}},
    ]
    response = {"req_1": {"data": {"body": {"song": {"list": items}}}}}
    client = client_for(lambda request: httpx.Response(200, json=response))

    assert QQProvider(client).search("有效", 10) == [Song("tx", "MID", "有效", "歌手", "专辑")]


def test_tx_truncates_results_when_upstream_ignores_limit():
    def handler(request):
        assert json.loads(request.content)["req_1"]["param"]["num_per_page"] == 1
        return httpx.Response(
            200,
            json={
                "req_1": {
                    "data": {
                        "body": {
                            "song": {"list": [{"mid": "ONE"}, {"mid": "TWO"}]}
                        }
                    }
                }
            },
        )

    assert [song.song_id for song in QQProvider(client_for(handler)).search("歌", 1)] == ["ONE"]


def test_tx_accepts_empty_result_list():
    response = {"req_1": {"data": {"body": {"song": {"list": []}}}}}
    client = client_for(lambda request: httpx.Response(200, json=response))
    assert QQProvider(client).search("不存在", 10) == []


def test_tx_rejects_malformed_top_level_json():
    client = client_for(lambda request: httpx.Response(200, text="not-json"))
    with pytest.raises(ProviderResponseError):
        QQProvider(client).search("晴天", 10)
