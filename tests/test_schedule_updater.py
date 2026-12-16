import time

from autodownloader.game_data import Schedule_store
from autodownloader.schedule_updater import Daily_schedule_updater


def make_store() -> Schedule_store:
    return Schedule_store({"stale": True})


class Failing_epg_pusher:
    def push(self):
        raise RuntimeError("socket unreachable")


def test_refresh_schedule_downloads_builds_writes_and_swaps(monkeypatch):
    calls = []
    fresh_schedule = {"fresh": True}

    def fake_download():
        calls.append("download")

    def fake_build():
        calls.append("build")
        return fresh_schedule

    def fake_write(schedule):
        calls.append(("write", schedule))

    monkeypatch.setattr("autodownloader.schedule.download_calendars", fake_download)
    monkeypatch.setattr("autodownloader.schedule.build_schedule", fake_build)
    monkeypatch.setattr("autodownloader.schedule.write_schedule_files", fake_write)

    store = make_store()
    updater = Daily_schedule_updater(store)

    assert updater.refresh_schedule() is True
    assert store.get_schedule() is fresh_schedule
    assert calls == ["download", "build", ("write", fresh_schedule)]


def test_refresh_schedule_keeps_the_old_schedule_when_the_build_fails(monkeypatch):
    def failing_build():
        raise RuntimeError("corrupt calendar")

    monkeypatch.setattr("autodownloader.schedule.download_calendars", lambda: None)
    monkeypatch.setattr("autodownloader.schedule.build_schedule", failing_build)
    monkeypatch.setattr("autodownloader.schedule.write_schedule_files", lambda schedule: None)

    store = make_store()
    updater = Daily_schedule_updater(store)

    assert updater.refresh_schedule() is False
    assert store.get_schedule() == {"stale": True}


def test_refresh_schedule_keeps_the_old_schedule_when_the_write_fails(monkeypatch):
    def failing_write(schedule):
        raise OSError("disk full")

    monkeypatch.setattr("autodownloader.schedule.download_calendars", lambda: None)
    monkeypatch.setattr("autodownloader.schedule.build_schedule", lambda: {"fresh": True})
    monkeypatch.setattr("autodownloader.schedule.write_schedule_files", failing_write)

    store = make_store()
    updater = Daily_schedule_updater(store)

    assert updater.refresh_schedule() is False
    assert store.get_schedule() == {"stale": True}


def test_start_refreshes_in_the_background(monkeypatch):
    monkeypatch.setattr("autodownloader.schedule.download_calendars", lambda: None)
    monkeypatch.setattr("autodownloader.schedule.build_schedule", lambda: {"fresh": True})
    monkeypatch.setattr("autodownloader.schedule.write_schedule_files", lambda schedule: None)

    store = make_store()
    updater = Daily_schedule_updater(store, refresh_interval_seconds=3600)
    updater.start()

    deadline = time.monotonic() + 5
    while store.get_schedule() != {"fresh": True} and time.monotonic() < deadline:
        time.sleep(0.01)

    assert store.get_schedule() == {"fresh": True}


def test_refresh_schedule_pushes_epg_after_writing_the_files(monkeypatch):
    calls = []

    def fake_download():
        calls.append("download")

    def fake_build():
        calls.append("build")
        return {"fresh": True}

    def fake_write(schedule):
        calls.append("write")

    class Recording_epg_pusher:
        def push(self):
            calls.append("push")

    monkeypatch.setattr("autodownloader.schedule.download_calendars", fake_download)
    monkeypatch.setattr("autodownloader.schedule.build_schedule", fake_build)
    monkeypatch.setattr("autodownloader.schedule.write_schedule_files", fake_write)

    updater = Daily_schedule_updater(make_store(), epg_pusher=Recording_epg_pusher())

    assert updater.refresh_schedule() is True
    assert calls == ["download", "build", "write", "push"]


def test_refresh_schedule_still_succeeds_when_the_epg_push_fails(monkeypatch):
    monkeypatch.setattr("autodownloader.schedule.download_calendars", lambda: None)
    monkeypatch.setattr("autodownloader.schedule.build_schedule", lambda: {"fresh": True})
    monkeypatch.setattr("autodownloader.schedule.write_schedule_files", lambda schedule: None)

    store = make_store()
    updater = Daily_schedule_updater(store, epg_pusher=Failing_epg_pusher())

    assert updater.refresh_schedule() is True
    assert store.get_schedule() == {"fresh": True}