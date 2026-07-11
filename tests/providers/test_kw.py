import httpx
import pytest

from downmusic.errors import ProviderResponseError
from downmusic.models import Song
from downmusic.providers.kw import KuwoProvider


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_kw_uses_numeric_musicrid_and_decodes_entities():
    def handler(request):
        assert request.method == "GET"
        assert request.url.copy_with(query=None) == httpx.URL("https://search.kuwo.cn/r.s")
        assert dict(request.url.params) == {
            "client": "kt",
            "all": "晴天",
            "pn": "0",
            "rn": "10",
            "uid": "2574109560",
            "ver": "kwplayer_ar_8.5.4.2",
            "vipver": "1",
            "ft": "music",
            "cluster": "0",
            "strategy": "2012",
            "encoding": "utf8",
            "rformat": "json",
            "vermerge": "1",
            "mobi": "1",
        }
        assert request.headers["referer"] == "https://www.kuwo.cn/"
        return httpx.Response(
            200,
            json={
                "abslist": [
                    {
                        "MUSICRID": "MUSIC_228908",
                        "SONGNAME": "晴&amp;天",
                        "ARTIST": "周杰伦 &amp; 阿信",
                        "ALBUM": "叶&lt;惠&gt;美",
                    }
                ]
            },
        )

    songs = KuwoProvider(client_for(handler)).search("晴天", 10)

    assert songs == [Song("kw", "228908", "晴&天", "周杰伦 & 阿信", "叶<惠>美")]


@pytest.mark.parametrize(("limit", "expected"), [(0, "1"), (99, "50")])
def test_kw_clamps_limit(limit, expected):
    def handler(request):
        assert request.url.params["rn"] == expected
        return httpx.Response(200, json={"abslist": []})

    assert KuwoProvider(client_for(handler)).search("晴天", limit) == []


def test_kw_skips_missing_ids_and_malformed_items_but_keeps_valid_siblings():
    response = {
        "abslist": [
            None,
            {"SONGNAME": "没有标识"},
            {"MUSICRID": "MUSIC_7", "SONGNAME": "有效", "ARTIST": "歌手", "ALBUM": "专辑"},
        ]
    }
    client = client_for(lambda request: httpx.Response(200, json=response))

    assert KuwoProvider(client).search("有效", 10) == [Song("kw", "7", "有效", "歌手", "专辑")]


def test_kw_skips_boolean_and_structured_ids():
    response = {
        "abslist": [
            {"MUSICRID": True, "SONGNAME": "布尔"},
            {"MUSICRID": [], "SONGNAME": "数组"},
            {"MUSICRID": {"id": "broken"}, "SONGNAME": "对象"},
            {"MUSICRID": "MUSIC_7", "SONGNAME": "有效", "ARTIST": "歌手", "ALBUM": "专辑"},
        ]
    }
    client = client_for(lambda request: httpx.Response(200, json=response))

    assert KuwoProvider(client).search("有效", 10) == [Song("kw", "7", "有效", "歌手", "专辑")]


def test_kw_skips_non_decimal_ids_after_music_prefix_is_removed():
    response = {
        "abslist": [
            {"MUSICRID": "MUSIC_ABC", "SONGNAME": "字母"},
            {"MUSICRID": "OTHER_7", "SONGNAME": "其他前缀"},
            {"MUSICRID": "MUSIC_7", "SONGNAME": "有效"},
        ]
    }
    client = client_for(lambda request: httpx.Response(200, json=response))

    assert KuwoProvider(client).search("有效", 10) == [Song("kw", "7", "有效", "", "")]


def test_kw_truncates_results_when_upstream_ignores_limit():
    def handler(request):
        assert request.url.params["rn"] == "1"
        return httpx.Response(
            200,
            json={
                "abslist": [
                    {"MUSICRID": "MUSIC_1", "SONGNAME": "一"},
                    {"MUSICRID": "MUSIC_2", "SONGNAME": "二"},
                ]
            },
        )

    assert [song.song_id for song in KuwoProvider(client_for(handler)).search("歌", 1)] == ["1"]


def test_kw_accepts_empty_result_list():
    client = client_for(lambda request: httpx.Response(200, json={"abslist": []}))
    assert KuwoProvider(client).search("不存在", 10) == []


def test_kw_rejects_malformed_top_level_json():
    client = client_for(lambda request: httpx.Response(200, text="not-json"))
    with pytest.raises(ProviderResponseError):
        KuwoProvider(client).search("晴天", 10)


def test_kw_rejects_valid_json_with_missing_response_path():
    client = client_for(lambda request: httpx.Response(200, json={}))
    with pytest.raises(ProviderResponseError):
        KuwoProvider(client).search("晴天", 10)


def test_kw_rejects_valid_json_with_non_list_response_path():
    client = client_for(lambda request: httpx.Response(200, json={"abslist": {}}))
    with pytest.raises(ProviderResponseError):
        KuwoProvider(client).search("晴天", 10)
