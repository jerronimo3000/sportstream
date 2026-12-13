import json
import xml.etree.ElementTree as ET

from autodownloader.schedule import build_schedule, write_schedule_files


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