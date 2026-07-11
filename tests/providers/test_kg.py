import httpx
import pytest

from downmusic.errors import ProviderResponseError
from downmusic.models import Song
from downmusic.providers.kg import KugouProvider


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_kg_uses_file_hash_and_decodes_entities():
    def handler(request):
        assert request.method == "GET"
        assert request.url.copy_with(query=None) == httpx.URL(
            "https://songsearch.kugou.com/song_search_v2"
        )
        assert dict(request.url.params) == {
            "keyword": "晴天",
            "page": "1",
            "pagesize": "10",
            "userid": "-1",
            "clientver": "",
            "platform": "WebFilter",
            "filter": "2",
            "iscorrection": "1",
            "privilege_filter": "0",
        }
        assert request.headers["referer"] == "https://www.kugou.com/"
        return httpx.Response(
            200,
            json={
                "data": {
                    "lists": [
                        {
                            "FileHash": "ABCDEF0123456789ABCDEF0123456789",
                            "SongName": "晴&amp;天",
                            "SingerName": "周杰伦 &amp; 阿信",
                            "AlbumName": "叶&lt;惠&gt;美",
                        }
                    ]
                }
            },
        )

    songs = KugouProvider(client_for(handler)).search("晴天", 10)

    assert songs == [
        Song("kg", "ABCDEF0123456789ABCDEF0123456789", "晴&天", "周杰伦 & 阿信", "叶<惠>美")
    ]


@pytest.mark.parametrize(("limit", "expected"), [(0, "1"), (99, "50")])
def test_kg_clamps_limit(limit, expected):
    def handler(request):
        assert request.url.params["pagesize"] == expected
        return httpx.Response(200, json={"data": {"lists": []}})

    assert KugouProvider(client_for(handler)).search("晴天", limit) == []


def test_kg_skips_missing_ids_and_malformed_items_but_keeps_valid_siblings():
    response = {
        "data": {
            "lists": [
                "bad",
                {"SongName": "没有标识"},
                {
                    "FileHash": "HASH",
                    "SongName": "有效",
                    "SingerName": "歌手",
                    "AlbumName": "专辑",
                },
            ]
        }
    }
    client = client_for(lambda request: httpx.Response(200, json=response))

    assert KugouProvider(client).search("有效", 10) == [Song("kg", "HASH", "有效", "歌手", "专辑")]


def test_kg_truncates_results_when_upstream_ignores_limit():
    def handler(request):
        assert request.url.params["pagesize"] == "1"
        return httpx.Response(
            200,
            json={"data": {"lists": [{"FileHash": "ONE"}, {"FileHash": "TWO"}]}},
        )

    assert [song.song_id for song in KugouProvider(client_for(handler)).search("歌", 1)] == ["ONE"]


def test_kg_accepts_empty_result_list():
    client = client_for(lambda request: httpx.Response(200, json={"data": {"lists": []}}))
    assert KugouProvider(client).search("不存在", 10) == []


def test_kg_rejects_malformed_top_level_json():
    client = client_for(lambda request: httpx.Response(200, text="not-json"))
    with pytest.raises(ProviderResponseError):
        KugouProvider(client).search("晴天", 10)
