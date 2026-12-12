from setup import *
from pytest import fixture
import pytest

site = Crackstreams(
    game=Game(
        "development",
        "development",
        "NFL",
        "Network",
        "time_1",
        "time_2",
        "development"
    )
)

async def get_playlist_request(site: Site_plugin) -> Playlist_request:
    return await site.get_playlist_request()

def test_main(playlist):
    playlist_request = asyncio.run(get_playlist_request(site))
    repackager = Stream_repackager_manual("test",playlist_request)
    segment_urls = repackager._get_new_segment_urls(playlist)
    assert list(segment_urls.keys())[0] == 4606


@fixture
def segment_urls() -> list[str]:
    return [
        r"https://p16-common-sign.tiktokcdn-eu.com/tiktok-obj-no/39a5eee9ef467949358e9115cb9cdde2~tplv-tiktokx-origin.image?dr=10395&refresh_token=670bb033&x-expires=1795597200&x-signature=eeHXzKyyrx%2FkrX5lgI3j9nNL09c%3D&t=4d5b0474&ps=13740610&shp=f21f527a&shcp=9b759fb9&idc=no1a",
        r"https://p19-common-sign.tiktokcdn-eu.com/tiktok-obj-no/9e9911993ef39fa6c8e3ece8f43a6bc7~tplv-tiktokx-origin.image?dr=10395&refresh_token=7d644e4d&x-expires=1795597200&x-signature=xwHo8EbojNLuX2xkdQdSX1zPtRc%3D&t=4d5b0474&ps=13740610&shp=f21f527a&shcp=9b759fb9&idc=no1a",
        r"https://p19-common-sign.tiktokcdn-eu.com/tiktok-obj-no/b244dd7079155578c1c4037d78330a9e~tplv-tiktokx-origin.image?dr=10395&refresh_token=e5d4bff5&x-expires=1795597200&x-signature=dl31PPLeIZldAOYbKB975FrqMJI%3D&t=4d5b0474&ps=13740610&shp=f21f527a&shcp=9b759fb9&idc=no1a",
        r"ttps://p16-common-sign.tiktokcdn-eu.com/tiktok-obj-no/284e1a6aa5097f427f22ea4642abf516~tplv-tiktokx-origin.image?dr=10395&refresh_token=573ed4b2&x-expires=1795597200&x-signature=eF4w6jIdYsjrjTbEuy%2BP9S%2Bk2cc%3D&t=4d5b0474&ps=13740610&shp=f21f527a&shcp=9b759fb9&idc=no1a"

    ]

@fixture
def playlist() -> str:
    return '#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:4\n#EXT-X-MEDIA-SEQUENCE:4606\n#EXTINF:4.204,\nhttps://p16-common-sign.tiktokcdn-eu.com/tiktok-obj-no/39a5eee9ef467949358e9115cb9cdde2~tplv-tiktokx-origin.image?dr=10395&refresh_token=670bb033&x-expires=1795597200&x-signature=eeHXzKyyrx%2FkrX5lgI3j9nNL09c%3D&t=4d5b0474&ps=13740610&shp=f21f527a&shcp=9b759fb9&idc=no1a\n#EXTINF:3.854,\nhttps://p19-common-sign.tiktokcdn-eu.com/tiktok-obj-no/9e9911993ef39fa6c8e3ece8f43a6bc7~tplv-tiktokx-origin.image?dr=10395&refresh_token=7d644e4d&x-expires=1795597200&x-signature=xwHo8EbojNLuX2xkdQdSX1zPtRc%3D&t=4d5b0474&ps=13740610&shp=f21f527a&shcp=9b759fb9&idc=no1a\n#EXTINF:3.854,\nhttps://p19-common-sign.tiktokcdn-eu.com/tiktok-obj-no/b244dd7079155578c1c4037d78330a9e~tplv-tiktokx-origin.image?dr=10395&refresh_token=e5d4bff5&x-expires=1795597200&x-signature=dl31PPLeIZldAOYbKB975FrqMJI%3D&t=4d5b0474&ps=13740610&shp=f21f527a&shcp=9b759fb9&idc=no1a\n#EXTINF:4.204,\nhttps://p16-common-sign.tiktokcdn-eu.com/tiktok-obj-no/284e1a6aa5097f427f22ea4642abf516~tplv-tiktokx-origin.image?dr=10395&refresh_token=573ed4b2&x-expires=1795597200&x-signature=eF4w6jIdYsjrjTbEuy%2BP9S%2Bk2cc%3D&t=4d5b0474&ps=13740610&shp=f21f527a&shcp=9b759fb9&idc=no1a\n'

@fixture
def segments() -> dict:
    pass

def test_segment_url_finder(playlist):
    print(playlist.splitlines())
    segment_urls = Segment_url_retriever(playlist).get_segment_urls()
    assert list(segment_urls.keys())[0] == 4606
    assert segment_urls[4606] == r"https://p16-common-sign.tiktokcdn-eu.com/tiktok-obj-no/39a5eee9ef467949358e9115cb9cdde2~tplv-tiktokx-origin.image?dr=10395&refresh_token=670bb033&x-expires=1795597200&x-signature=eeHXzKyyrx%2FkrX5lgI3j9nNL09c%3D&t=4d5b0474&ps=13740610&shp=f21f527a&shcp=9b759fb9&idc=no1a"

@pytest.mark.low_level
def test_ts_conversion(segments):
    pass