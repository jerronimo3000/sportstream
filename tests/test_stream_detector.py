import asyncio

import pytest

from autodownloader.stream_detector import (
    Playlist_request,
    Stream_detector,
    Stream_not_found,
    build_playlist_request,
    build_playlist_request_from_url,
    clean_headers,
    is_playlist_body,
    resolve_browser_env,
    score_content_type,
    score_url,
)


class FakeContext:
    async def cookies(self, url=None):
        return [{"name": "sid", "value": "abc"}]


class FakePage:
    def __init__(self):
        self.context = FakeContext()
        self.frames = []
        self.url = "https://example.com/page"

    def on(self, event, handler):
        pass

    def remove_listener(self, event, handler):
        pass

    async def wait_for_timeout(self, timeout):
        pass

    async def goto(self, *args, **kwargs):
        pass


class FakeRequest:
    def __init__(self, url, headers=None):
        self.url = url
        self.headers = headers or {}

    async def all_headers(self):
        return dict(self.headers)


class FakeResponse:
    def __init__(self, url, headers=None, request=None, body=b""):
        self.url = url
        self.headers = headers or {}
        self.request = request or FakeRequest(url)
        self._body = body

    async def body(self):
        return self._body


def test_score_url_recognizes_playlists():
    assert score_url("https://cdn.example.com/master.m3u8") == 4
    assert score_url("https://cdn.example.com/index.m3u") == 4
    assert score_url("https://cdn.example.com/playlist.txt") == 4
    assert score_url("https://cdn.example.com/playlist.txt?token=1") == 4


def test_score_url_ignores_documents_and_segments():
    assert score_url("https://cdn.example.com/index.html") == 0
    assert score_url("https://cdn.example.com/seg_00001.ts") == 0
    assert score_url("https://cdn.example.com/segment.m4s") == 0


def test_score_url_marks_direct_media():
    assert score_url("https://cdn.example.com/video.mp4") == 1


def test_score_content_type():
    assert score_content_type("application/vnd.apple.mpegurl") == 4
    assert score_content_type("application/x-mpegURL; charset=utf-8") == 4
    assert score_content_type("video/mp4") == 1
    assert score_content_type("text/html") == 0
    assert score_content_type(None) == 0


def test_is_playlist_body():
    assert is_playlist_body(b"#EXTM3U\n#EXT-X-VERSION:3\n")
    assert is_playlist_body(b"\n  #EXTM3U\n")
    assert not is_playlist_body(b"<!DOCTYPE html><html></html>")


def test_clean_headers_drops_pseudo_and_transport_headers():
    headers = {
        ":authority": "example.com",
        "host": "example.com",
        "content-length": "123",
        "cookie": "a=b",
        "accept-encoding": "gzip",
        "referer": "https://example.com/",
    }
    assert clean_headers(headers) == {"referer": "https://example.com/"}


def test_build_playlist_request_prefers_request_cookie():
    page = FakePage()
    request = FakeRequest(
        "https://cdn.example.com/master.m3u8",
        {
            "cookie": "request=1",
            "referer": "https://example.com/",
            "host": "cdn.example.com",
            "accept-encoding": "gzip",
        },
    )

    playlist_request = asyncio.run(build_playlist_request(page, request))

    assert isinstance(playlist_request, Playlist_request)
    assert playlist_request.url == "https://cdn.example.com/master.m3u8"
    assert playlist_request.cookies_header == "request=1"
    assert playlist_request.all_headers == {
        "referer": "https://example.com/",
        "accept-encoding": "identity",
    }


def test_build_playlist_request_from_url_uses_context_cookies():
    page = FakePage()

    playlist_request = asyncio.run(
        build_playlist_request_from_url(page, "https://cdn.example.com/master.m3u8")
    )

    assert playlist_request.cookies_header == "sid=abc"
    assert playlist_request.all_headers["accept-encoding"] == "identity"


def test_detector_accepts_playlist_url_candidate():
    page = FakePage()
    detector = Stream_detector(page, "https://example.com/page")
    response = FakeResponse("https://cdn.example.com/master.m3u8")
    detector._responses = [response]

    asyncio.run(detector._inspect_responses())

    assert detector._candidate is not None
    assert detector._candidate.url == "https://cdn.example.com/master.m3u8"


def test_detector_sniffs_mislabeled_playlist_body():
    page = FakePage()
    detector = Stream_detector(page, "https://example.com/page")
    request = FakeRequest("https://cdn.example.com/stream")
    response = FakeResponse(
        "https://cdn.example.com/stream",
        headers={"content-type": "text/plain"},
        request=request,
        body=b"#EXTM3U\n#EXT-X-VERSION:3\n",
    )
    detector._responses = [response]

    asyncio.run(detector._inspect_responses())

    assert detector._candidate is not None
    assert detector._candidate.url == "https://cdn.example.com/stream"


def test_detector_keeps_highest_scoring_candidate():
    page = FakePage()
    detector = Stream_detector(page, "https://example.com/page")

    detector._offer_candidate(score=1, url="https://cdn.example.com/video.mp4")
    detector._offer_candidate(score=4, url="https://cdn.example.com/master.m3u8")
    detector._offer_candidate(score=2, url="https://cdn.example.com/other")

    assert detector._candidate.url == "https://cdn.example.com/master.m3u8"


class Hanging_frame:
    """A frame whose JS never answers, like a provider page with a busy renderer."""

    url = "https://example.com/page"

    async def evaluate(self, script):
        await asyncio.sleep(3600)


def test_detector_skips_frame_whose_evaluate_hangs(monkeypatch):
    monkeypatch.setattr("autodownloader.stream_detector.FRAME_EVALUATE_TIMEOUT", 0.1)
    page = FakePage()
    page.frames = [Hanging_frame()]
    detector = Stream_detector(page, "https://example.com/page", timeout=0.2)

    with pytest.raises(Stream_not_found):
        asyncio.run(detector.detect())


def test_resolve_browser_env_preserves_valid_xauthority(tmp_path):
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    xauthority = tmp_path / "xauth_valid"
    xauthority.write_text("cookie")

    resolved = resolve_browser_env(
        {"DISPLAY": ":1", "XAUTHORITY": str(xauthority)},
        runtime_dirs=[runtime_dir],
    )

    assert resolved["DISPLAY"] == ":1"
    assert resolved["XAUTHORITY"] == str(xauthority)


def test_resolve_browser_env_recovers_from_relative_xauthority(tmp_path):
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    xauthority = runtime_dir / "xauth_abc"
    xauthority.write_text("cookie")

    resolved = resolve_browser_env(
        {
            "DISPLAY": ":0",
            "XAUTHORITY": "cod/run/user/1000/xauth_abc",
            "XDG_RUNTIME_DIR": str(runtime_dir),
        },
        runtime_dirs=[runtime_dir],
    )

    assert resolved["XAUTHORITY"] == str(xauthority)


def test_resolve_browser_env_discovers_xauthority_in_configured_runtime_dir(
    tmp_path,
):
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    xauthority = runtime_dir / "xauth_abc"
    xauthority.write_text("cookie")

    resolved = resolve_browser_env(
        {"XDG_RUNTIME_DIR": str(runtime_dir)},
        runtime_dirs=[runtime_dir],
    )

    assert resolved["DISPLAY"] == ":0"
    assert resolved["XAUTHORITY"] == str(xauthority)


def test_resolve_browser_env_discovers_dot_xauthority(tmp_path):
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    xauthority = runtime_dir / ".Xauthority"
    xauthority.write_text("cookie")

    resolved = resolve_browser_env(
        {"DISPLAY": ":0"},
        runtime_dirs=[runtime_dir],
    )

    assert resolved["XAUTHORITY"] == str(xauthority)
