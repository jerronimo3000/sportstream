from datetime import datetime

from autodownloader.game_data import Game, Schedule_store
from autodownloader.main import (
    Channel_pre_warmer,
    Stream_coordinator,
)
from autodownloader.plugins import Site_plugin


# Mid-game inside the window of the live game that install_live_game_schedule
# puts into the schedule store (2026-12-12T22:00Z -> 2026-12-13T02:00Z).
MID_GAME = datetime.fromisoformat("2026-12-12T23:00:00+00:00")


def make_game(game_id: str, time_start: str, time_end: str) -> Game:
    return Game(
        sport="basketball",
        league="NBA",
        team_1="team_1",
        team_2="team_2",
        time_start=time_start,
        time_end=time_end,
        id=game_id,
    )


def make_pre_warmer(coordinator: Stream_coordinator | None = None) -> Channel_pre_warmer:
    pre_warmer = Channel_pre_warmer(coordinator or Stream_coordinator())
    pre_warmer.search_time = MID_GAME
    return pre_warmer


def stub_plugin_factory(monkeypatch, started: list[str]):
    def factory(game):
        class Recording(Site_plugin):
            def start(self):
                started.append(self.game.id)

        return Recording(game)

    monkeypatch.setattr("autodownloader.main.Crackstreams_gy", factory)


def install_live_game_schedule(monkeypatch):
    """Replace the schedule store with one channel holding a game live at MID_GAME.

    The pre-warmer reads the schedule through game_data.SCHEDULE_STORE, so a
    synthetic store keeps these tests independent of the data files on disk.
    "spurs" is a real team key so the league lookup in nearest_game succeeds.
    """
    live_game = {
        "team_1": "spurs",
        "team_2": "cavaliers",
        "time_start": "2026-12-12T22:00:00+00:00",
        "time_end": "2026-12-13T02:00:00+00:00",
        "id": "11162612122200",
    }
    synthetic_schedule = {
        "basketball": {"channels": {"1": {"games": [live_game]}}},
    }
    monkeypatch.setattr(
        "autodownloader.game_data.SCHEDULE_STORE",
        Schedule_store(synthetic_schedule),
    )


def test_warm_all_channels_starts_plugin_for_live_game(monkeypatch):
    install_live_game_schedule(monkeypatch)
    pre_warmer = make_pre_warmer()
    started: list[str] = []
    stub_plugin_factory(monkeypatch, started)

    pre_warmer.warm_all_channels()

    assert started == ["11162612122200"]
    assert "11162612122200" in pre_warmer.coordinator.streams


def test_remove_finished_streams_drops_ended_plugin_without_repackager():
    coordinator = Stream_coordinator()
    coordinator.add_stream(
        "ended",
        Site_plugin(make_game("ended", "2026-12-12T20:00:00+00:00", "2026-12-12T22:00:00+00:00")),
    )
    coordinator.add_stream(
        "live",
        Site_plugin(make_game("live", "2026-12-12T22:00:00+00:00", "2026-12-13T02:00:00+00:00")),
    )
    coordinator.add_stream(
        "development",
        Site_plugin(make_game("development", "now", "later")),
    )

    pre_warmer = Channel_pre_warmer(coordinator)
    pre_warmer.search_time = datetime.fromisoformat("2026-12-13T00:00:00+00:00")
    pre_warmer.remove_finished_streams()

    assert set(coordinator.streams) == {"live", "development"}


def test_remove_finished_streams_keeps_plugins_with_repackager():
    coordinator = Stream_coordinator()
    ended = Site_plugin(
        make_game("ended", "2026-12-12T20:00:00+00:00", "2026-12-12T22:00:00+00:00")
    )
    ended._stream_repackager = object()
    coordinator.add_stream("ended", ended)

    pre_warmer = Channel_pre_warmer(coordinator)
    pre_warmer.search_time = datetime.fromisoformat("2026-12-13T00:00:00+00:00")
    pre_warmer.remove_finished_streams()

    assert set(coordinator.streams) == {"ended"}


def test_game_window_is_open_during_the_game():
    game = {"time_start": "2026-12-12T22:00:00+00:00", "time_end": "2026-12-13T02:00:00+00:00"}
    assert Channel_pre_warmer._game_window_is_open(game, MID_GAME) is True


def test_game_window_is_closed_before_pre_roll():
    game = {"time_start": "2026-12-13T00:00:00+00:00", "time_end": "2026-12-13T04:00:00+00:00"}
    assert Channel_pre_warmer._game_window_is_open(game, MID_GAME) is False


def test_game_window_is_closed_for_unparseable_times():
    game = {"time_start": "now", "time_end": "later"}
    assert Channel_pre_warmer._game_window_is_open(game, MID_GAME) is True