import requests

from autodownloader.plugins import (
    Playlist_request,
    validate_playlist_request,
)


MEDIA_PLAYLIST = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:6.0,\nseg0.ts\n"
MASTER_PLAYLIST = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nvariant/live.m3u8\n"
LIVE_URL = "https://cdn.example.com/live.m3u8"
VARIANT_URL = "https://cdn.example.com/variant/live.m3u8"


class Fake_response:
    def __init__(self, status_code: int = 200, content: bytes = b""):
        self.status_code = status_code
        self.content = content


def install_fake_get(monkeypatch, responses):
    """responses maps URL -> Fake_response or exception; records (url, headers)."""
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append((url, headers))
        outcome = responses[url]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr("autodownloader.plugins.requests.get", fake_get)
    return calls


def make_request(url: str = LIVE_URL) -> Playlist_request:
    return Playlist_request(
        url=url,
        cookies_header="sid=abc",
        all_headers={"user-agent": "test/1.0"},
    )


def test_direct_media_playlist_is_valid(monkeypatch):
    calls = install_fake_get(monkeypatch, {LIVE_URL: Fake_response(content=MEDIA_PLAYLIST)})

    assert validate_playlist_request(make_request()) is True
    assert calls[0][1]["Cookie"] == "sid=abc"
    assert calls[0][1]["user-agent"] == "test/1.0"


def test_forbidden_replay_is_invalid(monkeypatch):
    install_fake_get(monkeypatch, {LIVE_URL: Fake_response(status_code=403)})

    assert validate_playlist_request(make_request()) is False


def test_html_error_page_is_invalid(monkeypatch):
    install_fake_get(monkeypatch, {LIVE_URL: Fake_response(content=b"<html>oops</html>")})

    assert validate_playlist_request(make_request()) is False


def test_empty_body_is_invalid(monkeypatch):
    install_fake_get(monkeypatch, {LIVE_URL: Fake_response(content=b"")})

    assert validate_playlist_request(make_request()) is False


def test_connection_error_is_invalid(monkeypatch):
    install_fake_get(monkeypatch, {LIVE_URL: requests.ConnectionError("network down")})

    assert validate_playlist_request(make_request()) is False


def test_master_playlist_follows_first_variant(monkeypatch):
    calls = install_fake_get(
        monkeypatch,
        {
            LIVE_URL: Fake_response(content=MASTER_PLAYLIST),
            VARIANT_URL: Fake_response(content=MEDIA_PLAYLIST),
        },
    )

    assert validate_playlist_request(make_request()) is True
    assert len(calls) == 2


def test_master_playlist_without_variant_is_invalid(monkeypatch):
    install_fake_get(
        monkeypatch,
        {
            LIVE_URL: Fake_response(
                content=b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\n"
            )
        },
    )

    assert validate_playlist_request(make_request()) is False


def test_master_playlist_with_forbidden_variant_is_invalid(monkeypatch):
    install_fake_get(
        monkeypatch,
        {
            LIVE_URL: Fake_response(content=MASTER_PLAYLIST),
            VARIANT_URL: Fake_response(status_code=403),
        },
    )

    assert validate_playlist_request(make_request()) is False