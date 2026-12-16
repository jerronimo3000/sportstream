import json
import xml.etree.ElementTree as ET
from datetime import datetime

from autodownloader.schedule import (
    M3u_channel_string_creator,
    Schedule,
    build_schedule,
    write_schedule_files,
)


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


def make_channel_creator(sport: str, channel: str, output_format: str | None = None):
    """An m3u entry creator for a schedule channel; channel is the channel
    number as a string, the shape schedule.json has on disk."""
    return M3u_channel_string_creator(
        sport=sport,
        global_channel=1,
        sport_channel=channel,
        host_ip_and_port="192.168.50.109:8900",
        output_format=output_format,
    )


def test_single_digit_channel_display_name_is_zero_padded():
    # tvg-name and the display name get padded so channels sort correctly,
    # while tvg-id stays unpadded because epg.xml references it
    extinf, stream_url = make_channel_creator("basketball", "1").get_channel_string()
    assert 'tvg-name="basketball_01"' in extinf
    assert extinf.endswith(", basketball_01")
    assert 'tvg-id="basketball_1"' in extinf
    assert stream_url == "http://192.168.50.109:8900/basketball/1"


def test_double_digit_channel_display_name_is_unchanged():
    extinf, _ = make_channel_creator("football", "12").get_channel_string()
    assert 'tvg-name="football_12"' in extinf
    assert extinf.endswith(", football_12")


def test_tv_head_end_pipe_line_stays_unpadded():
    # tvheadend matches iptv muxes by the exact url string, so this line must
    # not change when channel names are padded
    _, pipe_line = make_channel_creator("basketball", "1", output_format="tv_head_end").get_channel_string()
    assert pipe_line == (
        "pipe:///usr/local/bin/tvhe_pipe_command.sh "
        "http://192.168.50.109:8900/basketball/1 basketball_1"
    )


def test_written_m3u_pads_display_names_and_keeps_tvg_ids(tmp_path):
    schedule = {"basketball": {"channels": {"1": {"games": []}, "12": {"games": []}}}}

    write_schedule_files(schedule, data_dir=tmp_path)

    m3u = (tmp_path / "channels.m3u").read_text()
    assert 'tvg-name="basketball_01"' in m3u
    assert 'tvg-id="basketball_1"' in m3u
    assert 'tvg-name="basketball_12"' in m3u
    assert 'tvg-id="basketball_12"' in m3u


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