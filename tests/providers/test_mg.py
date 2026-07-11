import httpx
import pytest

from downmusic.errors import ProviderResponseError
from downmusic.models import Song
from downmusic.providers.mg import MiguProvider


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_mg_uses_copyright_id_and_decodes_entities():
    def handler(request):
        assert request.method == "GET"
        assert request.url.copy_with(query=None) == httpx.URL(
            "https://m.music.migu.cn/migu/remoting/scr_search_tag"
        )
        assert dict(request.url.params) == {
            "keyword": "晴天",
            "pgc": "1",
            "rows": "10",
            "type": "2",
        }
        assert request.headers["referer"] == "https://music.migu.cn/"
        return httpx.Response(
            200,
            json={
                "musics": [
                    {
                        "copyrightId": "60054701938",
                        "songName": "晴&amp;天",
                        "singerName": "周杰伦 &amp; 阿信",
                        "albumName": "叶&lt;惠&gt;美",
                    }
                ]
            },
        )

    songs = MiguProvider(client_for(handler)).search("晴天", 10)

    assert songs == [Song("mg", "60054701938", "晴&天", "周杰伦 & 阿信", "叶<惠>美")]


@pytest.mark.parametrize(("limit", "expected"), [(0, "1"), (99, "50")])
def test_mg_clamps_limit(limit, expected):
    def handler(request):
        assert request.url.params["rows"] == expected
        return httpx.Response(200, json={"musics": []})

    assert MiguProvider(client_for(handler)).search("晴天", limit) == []


def test_mg_skips_missing_ids_and_malformed_items_but_keeps_valid_siblings():
    response = {
        "musics": [
            [],
            {"songName": "没有标识"},
            {"copyrightId": "7", "songName": "有效", "singerName": "歌手", "albumName": "专辑"},
        ]
    }
    client = client_for(lambda request: httpx.Response(200, json=response))

    assert MiguProvider(client).search("有效", 10) == [Song("mg", "7", "有效", "歌手", "专辑")]


def test_mg_truncates_results_when_upstream_ignores_limit():
    def handler(request):
        assert request.url.params["rows"] == "1"
        return httpx.Response(
            200,
            json={"musics": [{"copyrightId": "1"}, {"copyrightId": "2"}]},
        )

    assert [song.song_id for song in MiguProvider(client_for(handler)).search("歌", 1)] == ["1"]


def test_mg_accepts_empty_result_list():
    client = client_for(lambda request: httpx.Response(200, json={"musics": []}))
    assert MiguProvider(client).search("不存在", 10) == []


def test_mg_rejects_malformed_top_level_json():
    client = client_for(lambda request: httpx.Response(200, text="not-json"))
    with pytest.raises(ProviderResponseError):
        MiguProvider(client).search("晴天", 10)
