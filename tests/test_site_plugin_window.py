from datetime import datetime, timedelta, timezone

from autodownloader.game_data import Game
from autodownloader.plugins import Site_plugin


def make_plugin(time_start: str, time_end: str) -> Site_plugin:
    game = Game(
        sport="football",
        league="NFL",
        team_1="team_1",
        team_2="team_2",
        time_start=time_start,
        time_end=time_end,
        id="window_test_game",
    )
    return Site_plugin(game)


def iso(offset: timedelta) -> str:
    return (datetime.now(timezone.utc) + offset).isoformat()


def test_window_open_for_game_starting_soon():
    plugin = make_plugin(
        time_start=iso(timedelta(minutes=10)),
        time_end=iso(timedelta(hours=4)),
    )
    assert plugin._is_setup_window_open() is True


def test_window_closed_for_game_far_in_the_future():
    plugin = make_plugin(
        time_start=iso(timedelta(days=30)),
        time_end=iso(timedelta(days=30, hours=5)),
    )
    assert plugin._is_setup_window_open() is False


def test_window_closed_for_ended_game():
    plugin = make_plugin(
        time_start=iso(timedelta(hours=5)),
        time_end=iso(timedelta(hours=1)),
    )
    assert plugin._is_setup_window_open() is False


def test_window_open_for_unparseable_times():
    plugin = make_plugin(time_start="now", time_end="later")
    assert plugin._is_setup_window_open() is True


def test_window_opens_when_game_reaches_pre_roll():
    plugin = make_plugin(
        time_start=iso(timedelta(minutes=Site_plugin.setup_pre_roll // 60)),
        time_end=iso(timedelta(hours=4)),
    )
    assert plugin._is_setup_window_open() is True


def test_start_does_not_spawn_thread_for_far_future_game():
    plugin = make_plugin(
        time_start=iso(timedelta(days=30)),
        time_end=iso(timedelta(days=30, hours=5)),
    )
    plugin.start()
    assert plugin._setup_thread is None


def test_start_does_not_spawn_thread_for_ended_game():
    plugin = make_plugin(
        time_start=iso(timedelta(hours=5)),
        time_end=iso(timedelta(hours=1)),
    )
    plugin.start()
    assert plugin._setup_thread is None