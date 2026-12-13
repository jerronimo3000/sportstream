import asyncio

import pytest

from autodownloader.plugins import (
    Crackstreams_gy,
    Playlist_request,
    Site_plugin,
    Stream_not_found,
    extract_embed_urls,
)


NFL99_EVENT_HTML = r'''
<html><body>
<div id="linkSelector"></div>
<div id="videoPlayer">Loading stream.</div>
<script>
const allStreams = [{"label":"Link 1 HD","type":"external","value":"https:\/\/juniorplay.li\/crack-nfl\/nfl-network\/"},{"label":"Link 2 HD","type":"external","value":"https:\/\/taifood-blog.asia\/embed\/nfl-network"},{"label":"Link 3 HD","type":"external","value":"https:\/\/blogs.st\/ms\/TkZMIE5ldHdvcms\/"},{"label":"Link 4 HD","type":"external","value":"https:\/\/flyembed.sbs\/embed\/51.php"}];
</script>
</body></html>
'''

NFL99_PROVIDER_URLS = [
    "https://juniorplay.li/crack-nfl/nfl-network/",
    "https://taifood-blog.asia/embed/nfl-network",
    "https://blogs.st/ms/TkZMIE5ldHdvcms/",
    "https://flyembed.sbs/embed/51.php",
]


class Stub_game:
    def __init__(self, game_id="game1", time_end="2099-01-01T00:00:00"):
        self.id = game_id
        self.time_start = "2020-01-01T00:00:00"
        self.time_end = time_end


def make_request(url):
    return Playlist_request(
        url=url,
        cookies_header="sid=abc",
        all_headers={"user-agent": "test"},
    )


def make_plugin(page_url, providers=None, **kwargs):
    class Rotation_test_plugin(Site_plugin):
        @property
        async def stream_page_url(self):
            return page_url

        async def resolve_provider_urls(self):
            if providers is not None:
                return list(providers)
            return await super().resolve_provider_urls()

    return Rotation_test_plugin(game=Stub_game(**kwargs))


class Fake_page:
    def __init__(self, html):
        self.html = html
        self.visited_urls = []

    async def goto(self, url):
        self.visited_urls.append(url)

    async def content(self):
        return self.html


def install_fake_detector(monkeypatch, outcomes):
    """Script detector behavior per URL: outcome is an exception or a request."""
    attempts = []

    class Fake_detector:
        def __init__(self, page, url, *, timeout=30):
            self.url = url
            attempts.append(url)

        async def detect(self):
            outcome = outcomes[self.url]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    monkeypatch.setattr("autodownloader.plugins.Stream_detector", Fake_detector)
    return attempts


def install_fake_detect_sync(monkeypatch, outcomes):
    """Script detect_stream_sync behavior per URL."""
    calls = []

    def fake_detect(url, timeout=30):
        calls.append(url)
        outcome = outcomes[url]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr("autodownloader.plugins.detect_stream_sync", fake_detect)
    return calls


@pytest.fixture(autouse=True)
def accept_every_playlist(monkeypatch):
    """Provider rotation is under test here; playlist validation has its own tests."""
    monkeypatch.setattr(
        "autodownloader.plugins.validate_playlist_request", lambda request: True
    )


def test_extract_embed_urls_parses_nfl99_array():
    urls = extract_embed_urls(NFL99_EVENT_HTML)
    assert urls == NFL99_PROVIDER_URLS


def test_extract_embed_urls_missing_array_returns_empty():
    assert extract_embed_urls("<html><body>no streams here</body></html>") == []


def test_extract_embed_urls_malformed_json_returns_empty():
    html = "allStreams = [{broken json,,];"
    assert extract_embed_urls(html) == []


def test_extract_embed_urls_skips_non_http_values():
    html = (
        'allStreams = [{"label":"bad","value":"not-a-url"},'
        '{"label":"good","value":"https://embed.example.com/x"}];'
    )
    assert extract_embed_urls(html) == ["https://embed.example.com/x"]


def test_order_provider_urls_puts_last_good_first():
    plugin = make_plugin("https://a.example.com")
    plugin._last_good_provider = "https://c.example.com"
    urls = ["https://a.example.com", "https://b.example.com", "https://c.example.com"]
    assert plugin._order_provider_urls(urls) == [
        "https://c.example.com",
        "https://a.example.com",
        "https://b.example.com",
    ]


def test_order_provider_urls_deduplicates():
    plugin = make_plugin("https://a.example.com")
    urls = ["https://a.example.com", "https://b.example.com", "https://a.example.com"]
    assert plugin._order_provider_urls(urls) == [
        "https://a.example.com",
        "https://b.example.com",
    ]


def test_order_provider_urls_ignores_stale_last_good():
    plugin = make_plugin("https://a.example.com")
    plugin._last_good_provider = "https://removed.example.com"
    urls = ["https://a.example.com", "https://b.example.com"]
    assert plugin._order_provider_urls(urls) == urls


def test_initial_detection_rotates_until_success(monkeypatch):
    plugin = make_plugin(
        "https://a.example.com",
        providers=["https://a.example.com", "https://b.example.com"],
    )
    plugin._page = object()
    outcomes = {
        "https://a.example.com": Stream_not_found("dead"),
        "https://b.example.com": make_request("https://cdn.example.com/b.m3u8"),
    }
    attempts = install_fake_detector(monkeypatch, outcomes)

    request = asyncio.run(plugin.get_playlist_request())

    assert request.url == "https://cdn.example.com/b.m3u8"
    assert attempts == ["https://a.example.com", "https://b.example.com"]
    assert plugin._last_good_provider == "https://b.example.com"
    assert plugin._provider_urls == list(outcomes.keys())


def test_initial_detection_all_providers_fail(monkeypatch):
    plugin = make_plugin("https://a.example.com")
    plugin._page = object()
    outcomes = {"https://a.example.com": Stream_not_found("dead")}
    install_fake_detector(monkeypatch, outcomes)

    with pytest.raises(Stream_not_found):
        asyncio.run(plugin.get_playlist_request())


def test_initial_detection_stops_when_game_ends(monkeypatch):
    plugin = make_plugin(
        "https://a.example.com", time_end="2020-01-01T00:00:00"
    )
    plugin._page = object()
    attempts = install_fake_detector(monkeypatch, {})

    with pytest.raises(Stream_not_found):
        asyncio.run(plugin.get_playlist_request())
    assert attempts == []


def test_reacquire_rotates_cached_providers(monkeypatch):
    plugin = make_plugin("https://a.example.com")
    plugin._provider_urls = ["https://a.example.com", "https://b.example.com"]
    plugin._last_good_provider = "https://a.example.com"
    outcomes = {
        "https://a.example.com": Stream_not_found("dead"),
        "https://b.example.com": make_request("https://cdn.example.com/b.m3u8"),
    }
    calls = install_fake_detect_sync(monkeypatch, outcomes)

    request = plugin._reacquire_playlist_request()

    assert request.url == "https://cdn.example.com/b.m3u8"
    assert calls == ["https://a.example.com", "https://b.example.com"]


def test_reacquire_all_providers_fail(monkeypatch):
    plugin = make_plugin("https://a.example.com")
    plugin._provider_urls = ["https://a.example.com", "https://b.example.com"]
    outcomes = {
        "https://a.example.com": Stream_not_found("dead"),
        "https://b.example.com": Stream_not_found("dead too"),
    }
    install_fake_detect_sync(monkeypatch, outcomes)

    with pytest.raises(Stream_not_found):
        plugin._reacquire_playlist_request()


def test_reacquire_falls_back_to_stream_page_url(monkeypatch):
    plugin = make_plugin("https://a.example.com")
    plugin._stream_page_url = "https://a.example.com"
    plugin._provider_urls = None
    calls = install_fake_detect_sync(
        monkeypatch,
        {"https://a.example.com": make_request("https://cdn.example.com/a.m3u8")},
    )

    request = plugin._reacquire_playlist_request()

    assert request.url == "https://cdn.example.com/a.m3u8"
    assert calls == ["https://a.example.com"]


def test_reacquire_without_any_url_raises(monkeypatch):
    plugin = make_plugin("https://a.example.com")
    plugin._provider_urls = None
    plugin._stream_page_url = None
    install_fake_detect_sync(monkeypatch, {})

    with pytest.raises(Stream_not_found):
        plugin._reacquire_playlist_request()


def test_reacquire_stops_when_game_ends(monkeypatch):
    plugin = make_plugin(
        "https://a.example.com", time_end="2020-01-01T00:00:00"
    )
    plugin._provider_urls = ["https://a.example.com", "https://b.example.com"]
    calls = install_fake_detect_sync(monkeypatch, {})

    with pytest.raises(Stream_not_found):
        plugin._reacquire_playlist_request()
    assert calls == []


def test_gy_resolves_embed_urls_from_event_page():
    plugin = Crackstreams_gy(game=Stub_game())
    plugin._page = Fake_page(NFL99_EVENT_HTML)
    plugin._stream_page_url = "https://nfl99.com/event/nfl-network"

    urls = asyncio.run(plugin.resolve_provider_urls())

    assert urls == NFL99_PROVIDER_URLS
    assert plugin._page.visited_urls == ["https://nfl99.com/event/nfl-network"]


def test_gy_falls_back_to_event_page_without_provider_array():
    plugin = Crackstreams_gy(game=Stub_game())
    plugin._page = Fake_page("<html><body>plain page</body></html>")
    plugin._stream_page_url = "https://nfl99.com/event/some-game"

    urls = asyncio.run(plugin.resolve_provider_urls())

    assert urls == ["https://nfl99.com/event/some-game"]


def test_default_resolve_provider_urls_returns_single_url():
    plugin = make_plugin("https://a.example.com")

    urls = asyncio.run(plugin.resolve_provider_urls())

    assert urls == ["https://a.example.com"]


def test_default_resolve_provider_urls_handles_plain_attribute():
    class Development_like(Site_plugin):
        def __init__(self, url):
            self.stream_page_url = url
            Site_plugin.__init__(self, game=Stub_game())

    plugin = Development_like("https://a.example.com")

    urls = asyncio.run(plugin.resolve_provider_urls())

    assert urls == ["https://a.example.com"]


def test_order_provider_urls_puts_demoted_last():
    plugin = make_plugin("https://a.example.com")
    plugin._last_good_provider = "https://b.example.com"
    plugin._demoted_providers = ["https://b.example.com"]
    urls = ["https://a.example.com", "https://b.example.com", "https://c.example.com"]
    assert plugin._order_provider_urls(urls) == [
        "https://a.example.com",
        "https://c.example.com",
        "https://b.example.com",
    ]


def test_reacquire_demotes_provider_on_second_consecutive_call(monkeypatch):
    plugin = make_plugin("https://a.example.com")
    plugin._provider_urls = ["https://a.example.com", "https://b.example.com"]
    plugin._last_good_provider = "https://a.example.com"
    outcomes = {
        "https://a.example.com": make_request("https://cdn/a.m3u8"),
        "https://b.example.com": make_request("https://cdn/b.m3u8"),
    }
    calls = install_fake_detect_sync(monkeypatch, outcomes)

    plugin._reacquire_playlist_request()  # first: last-good first, no demotion yet
    plugin._reacquire_playlist_request()  # second: no stable run between -> demote a

    assert calls == ["https://a.example.com", "https://b.example.com"]


def test_reacquire_walks_through_all_providers_without_stability(monkeypatch):
    plugin = make_plugin("https://a.example.com")
    plugin._provider_urls = ["https://a.example.com", "https://b.example.com"]
    plugin._last_good_provider = "https://a.example.com"
    outcomes = {
        "https://a.example.com": make_request("https://cdn/a.m3u8"),
        "https://b.example.com": make_request("https://cdn/b.m3u8"),
    }
    calls = install_fake_detect_sync(monkeypatch, outcomes)

    plugin._reacquire_playlist_request()  # order [a, b] -> a
    plugin._reacquire_playlist_request()  # demote a -> order [b, a] -> b
    plugin._reacquire_playlist_request()  # demote b -> all demoted -> order [a, b] -> a

    assert calls == [
        "https://a.example.com",
        "https://b.example.com",
        "https://a.example.com",
    ]


def test_note_playback_stable_resets_demotions(monkeypatch):
    plugin = make_plugin("https://a.example.com")
    plugin._provider_urls = ["https://a.example.com", "https://b.example.com"]
    plugin._last_good_provider = "https://a.example.com"
    outcomes = {
        "https://a.example.com": make_request("https://cdn/a.m3u8"),
        "https://b.example.com": make_request("https://cdn/b.m3u8"),
    }
    calls = install_fake_detect_sync(monkeypatch, outcomes)

    plugin._reacquire_playlist_request()  # order [a, b] -> a
    plugin._reacquire_playlist_request()  # demote a -> order [b, a] -> b
    plugin.note_playback_stable()         # stable run: clear demotions + counter
    plugin._reacquire_playlist_request()  # fresh: last-good (b) first again -> b

    assert calls == [
        "https://a.example.com",
        "https://b.example.com",
        "https://b.example.com",
    ]


def test_set_stream_repackager_passes_stability_hook(monkeypatch):
    plugin = make_plugin("https://a.example.com")
    plugin._page = object()
    install_fake_detector(monkeypatch, {"https://a.example.com": make_request("https://cdn/a.m3u8")})
    captured = {}

    class Stub_repackager:
        def __init__(self, *args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs

    monkeypatch.setattr("autodownloader.plugins.Stream_repackager_ffmpeg", Stub_repackager)

    asyncio.run(plugin.set_stream_repackager())

    assert captured["kwargs"]["on_stable"] == plugin.note_playback_stable
    assert captured["kwargs"]["on_finished"] == plugin._notify_finished
    assert captured["kwargs"]["reacquire_request"] == plugin._reacquire_playlist_request


def reject_all_but(monkeypatch, alive_suffix):
    monkeypatch.setattr(
        "autodownloader.plugins.validate_playlist_request",
        lambda request: request.url.endswith(alive_suffix),
    )


def test_initial_detection_rejects_provider_with_dead_playlist(monkeypatch):
    plugin = make_plugin(
        "https://a.example.com",
        providers=["https://a.example.com", "https://b.example.com"],
    )
    plugin._page = object()
    outcomes = {
        "https://a.example.com": make_request("https://cdn.example.com/dead.m3u8"),
        "https://b.example.com": make_request("https://cdn.example.com/alive.m3u8"),
    }
    attempts = install_fake_detector(monkeypatch, outcomes)
    reject_all_but(monkeypatch, "/alive.m3u8")

    request = asyncio.run(plugin.get_playlist_request())

    assert request.url == "https://cdn.example.com/alive.m3u8"
    assert attempts == ["https://a.example.com", "https://b.example.com"]
    assert plugin._demoted_providers == ["https://a.example.com"]


def test_reacquire_rejects_provider_with_dead_playlist(monkeypatch):
    plugin = make_plugin("https://a.example.com")
    plugin._provider_urls = ["https://a.example.com", "https://b.example.com"]
    outcomes = {
        "https://a.example.com": make_request("https://cdn.example.com/dead.m3u8"),
        "https://b.example.com": make_request("https://cdn.example.com/alive.m3u8"),
    }
    calls = install_fake_detect_sync(monkeypatch, outcomes)
    reject_all_but(monkeypatch, "/alive.m3u8")

    request = plugin._reacquire_playlist_request()

    assert request.url == "https://cdn.example.com/alive.m3u8"
    assert calls == ["https://a.example.com", "https://b.example.com"]
    assert plugin._demoted_providers == ["https://a.example.com"]