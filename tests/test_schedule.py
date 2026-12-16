import json
import xml.etree.ElementTree as ET
from datetime import datetime

from autodownloader.schedule import Schedule, build_schedule, write_schedule_files


def test_build_schedule_serves_nba_and_nfl_only():
    schedule = build_schedule()
    assert set(schedule) == {"basketball", "football"}


def test_build_schedule_uses_string_channel_keys():
    # consumers index channels with string numbers, the shape schedule.json has
    schedule = build_schedule()
    for sport in schedule.values():
        for channel in sport["channels"]:
            assert isinstance(channel, str)


def test_write_schedule_files_writes_every_artifact(tmp_path):
    schedule = build_schedule()

    write_schedule_files(schedule, data_dir=tmp_path)

    written_schedule = json.loads((tmp_path / "schedule.json").read_text())
    assert written_schedule == schedule
    assert (tmp_path / "channels.m3u").read_text().startswith("#EXTM3U")
    assert (tmp_path / "channels_tv_head_end.m3u").read_text().startswith("#EXTM3U")
    epg_xml = (tmp_path / "epg.xml").read_text()
    assert ET.fromstring(epg_xml).tag == "tv"


def make_game(game_id: str, start_hour: str, end_hour: str) -> dict:
    """A game window on 2026-12-20; start_hour and end_hour are 0-padded, e.g. "13"."""
    return {
        "id": game_id,
        "team_1": f"{game_id}_home",
        "team_2": f"{game_id}_away",
        "time_start": f"2026-12-20T{start_hour}:00:00+00:00",
        "time_end": f"2026-12-20T{end_hour}:00:00+00:00",
    }


def games_by_channel(schedule: Schedule) -> dict:
    return {
        channel: [game["id"] for game in data["games"]]
        for channel, data in schedule.schedule["channels"].items()
    }


def windows_overlap(game: dict, other: dict) -> bool:
    game_start = datetime.fromisoformat(game["time_start"])
    game_end = datetime.fromisoformat(game["time_end"])
    other_start = datetime.fromisoformat(other["time_start"])
    other_end = datetime.fromisoformat(other["time_end"])
    return game_start < other_end and other_start < game_end


def test_overlapping_games_take_new_channels_and_reuse_finished_ones():
    # g2 overlaps g1 and so needs channel 2; g3 overlaps g2 but not g1, so it
    # belongs back on channel 1.
    schedule = Schedule()
    schedule.add_games([
        make_game("g1", "12", "15"),
        make_game("g2", "13", "16"),
        make_game("g3", "15", "18"),
    ])
    assert games_by_channel(schedule) == {1: ["g1", "g3"], 2: ["g2"]}


def test_add_games_ignores_input_order():
    # The earliest game of the day claims channel 1 no matter what order the
    # games arrive in.
    games = [
        make_game("g1", "12", "15"),
        make_game("g2", "13", "16"),
        make_game("g3", "15", "18"),
    ]
    schedule = Schedule()
    schedule.add_games(list(reversed(games)))
    assert games_by_channel(schedule) == {1: ["g1", "g3"], 2: ["g2"]}


def test_back_to_back_games_share_a_channel():
    # The first window ends exactly when the second begins; touching windows
    # are not an overlap.
    schedule = Schedule()
    schedule.add_games([
        make_game("g1", "00", "04"),
        make_game("g2", "04", "08"),
    ])
    assert games_by_channel(schedule) == {1: ["g1", "g2"]}


def test_every_game_sits_on_the_lowest_free_channel():
    schedule = build_schedule()
    for sport in schedule.values():
        channels = sport["channels"]
        channel_numbers = sorted(channels, key=int)
        for channel in channel_numbers:
            for game in channels[channel]["games"]:
                for lower_channel in channel_numbers:
                    if int(lower_channel) >= int(channel):
                        break
                    lower_games = channels[lower_channel]["games"]
                    assert any(windows_overlap(game, other) for other in lower_games), (
                        f"{sport}: {game['id']} on channel {channel} "
                        f"but channel {lower_channel} was free"
                    )