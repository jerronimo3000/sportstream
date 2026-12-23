import os
import time
from pathlib import Path

import pytest

from autodownloader.plugins import (
    Playlist_request,
    Stream_repackager_ffmpeg,
)


class Fake_process:
    def __init__(self, command):
        self.command = command
        self.returncode = None
        self.terminate_calls = 0

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminate_calls += 1
        self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


class Fake_completed:
    def __init__(self, stdout):
        self.stdout = stdout
        self.returncode = 0


class Ffprobe_stub:
    """Stands in for subprocess.run so a test controls what ffprobe 'sees'.

    Setting highest_pts makes every probed segment report that as its only
    packet timestamp; leaving it None makes ffprobe find nothing.
    """

    def __init__(self):
        self.highest_pts = None
        self.calls = []

    def run(self, command, **kwargs):
        self.calls.append(command)
        stdout = "" if self.highest_pts is None else f"{self.highest_pts},\n"
        return Fake_completed(stdout)


@pytest.fixture
def processes(monkeypatch):
    started = []

    def fake_popen(command):
        process = Fake_process(command)
        started.append(process)
        return process

    monkeypatch.setattr("autodownloader.plugins.subprocess.Popen", fake_popen)
    return started


@pytest.fixture
def repackager_env(monkeypatch, processes):
    monkeypatch.setattr(Stream_repackager_ffmpeg, "segment_parent_dir", Path("/tmp/opencode/sportstream_test"))
    monkeypatch.setattr(Stream_repackager_ffmpeg, "check_interval", 3600)
    ffprobe = Ffprobe_stub()
    monkeypatch.setattr("autodownloader.plugins.subprocess.run", ffprobe.run)
    return ffprobe


@pytest.fixture
def playlist_request():
    return Playlist_request(
        url="https://cdn.example.com/stream/master.m3u8",
        cookies_header="sid=abc",
        all_headers={"user-agent": "test"},
    )


def write_playlist(output_dir: Path, segment_ids: list[int]):
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        "#EXT-X-TARGETDURATION:6",
        f"#EXT-X-MEDIA-SEQUENCE:{segment_ids[0]}",
    ]
    for segment_id in segment_ids:
        lines.append("#EXTINF:6.0,")
        lines.append(f"seg_{segment_id:08d}.ts")
    (output_dir / "index.m3u8").write_text("\n".join(lines))


def command_value(command: list[str], option: str) -> str:
    return command[command.index(option) + 1]


def test_fresh_start_begins_at_one(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    assert int(command_value(processes[-1].command, "-start_number")) == 1
    repackager.stop()


def test_playlist_rewrites_segment_urls(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    write_playlist(repackager.output_dir, [1, 2])
    playlist = repackager.playlist
    assert f"{repackager.host_address}/playlist/game1/segments/00000001.ts" in playlist
    assert f"{repackager.host_address}/playlist/game1/segments/00000002.ts" in playlist
    assert "seg_00000001.ts" not in playlist
    repackager.stop()


def test_playlist_returns_none_when_ffmpeg_playlist_missing(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    assert repackager.playlist is None
    repackager.stop()


def test_serve_segment_missing_returns_404(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    response = repackager.serve_segment("00000099")
    assert response.status_code == 404
    repackager.stop()


def test_serve_segment_serves_existing_file(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    segment_path = repackager.output_dir / "seg_00000001.ts"
    segment_path.write_bytes(b"\x47" * 188 * 10)
    response = repackager.serve_segment("00000001")
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "video/mp2t"
    repackager.stop()


def test_reconnect_continues_segment_numbering(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    for segment_id in range(3, 8):
        (repackager.output_dir / f"seg_{segment_id:08d}.ts").touch()
    repackager.reconnect()
    assert int(command_value(processes[-1].command, "-start_number")) == 8
    repackager.stop()


def test_reconnect_on_empty_directory_restarts_at_one(repackager_env, playlist_request, processes):
    # The first ffmpeg attempt often dies before writing any segment (e.g. a
    # CDN 403). With no slate showing the player anything, restarting on an
    # empty directory may begin at media sequence 1 again.
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    repackager.remove_files()
    repackager.reconnect()
    assert int(command_value(processes[-1].command, "-start_number")) == 1
    repackager.stop()


def test_reconnect_caps_segment_files(repackager_env, playlist_request, processes):
    # Watchdog restarts orphan the previous run's segments, which ffmpeg's
    # delete_segments never reclaims; the directory cap must hold after that.
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    for segment_id in range(1, 21):
        (repackager.output_dir / f"seg_{segment_id:08d}.ts").touch()
    repackager.reconnect()
    remaining = sorted(path.name for path in repackager.output_dir.glob("seg_*.ts"))
    assert remaining == [f"seg_{segment_id:08d}.ts" for segment_id in range(9, 21)]
    assert int(command_value(processes[-1].command, "-start_number")) == 21
    repackager.stop()


def test_reconnect_removes_orphaned_temp_files(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    (repackager.output_dir / "seg_00000001.ts").touch()
    (repackager.output_dir / "seg_00000002.ts.tmp").touch()
    repackager.reconnect()
    remaining = sorted(path.name for path in repackager.output_dir.iterdir())
    assert remaining == ["seg_00000001.ts"]
    repackager.stop()


def test_start_applies_positive_pts_offset(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    offset = float(command_value(processes[-1].command, "-output_ts_offset"))
    assert offset == Stream_repackager_ffmpeg.pts_anchor
    repackager.stop()


def test_start_disables_mux_delay(repackager_env, playlist_request, processes):
    # ffmpeg's default mux delay starts its output a fixed lead-in above
    # -output_ts_offset; zeroing it is what makes the continuation offset land
    # exactly where the previous run left off, for any stream.
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    assert command_value(processes[-1].command, "-muxdelay") == "0"
    repackager.stop()


def test_pts_offset_continues_from_last_written_segment(repackager_env, playlist_request, processes):
    # The offset must resume from the timestamp the previous run actually
    # reached, not from a wall clock, so a restart punches no hole in the
    # player timeline. -muxdelay 0 (see test_start_disables_mux_delay) removes
    # ffmpeg's default mux delay so the new run begins exactly here.
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    (repackager.output_dir / "seg_00000005.ts").touch()
    repackager_env.highest_pts = 15918.208
    repackager.reconnect()
    offset = float(command_value(processes[-1].command, "-output_ts_offset"))
    expected = 15918.208 + Stream_repackager_ffmpeg.restart_gap
    assert offset == pytest.approx(expected)
    repackager.stop()


def test_pts_offset_holds_last_known_when_probe_fails(repackager_env, playlist_request, processes):
    # A corrupt or unreadable segment must not drag the timeline back to the
    # anchor; the last timestamp the repackager saw is the safe floor.
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    (repackager.output_dir / "seg_00000001.ts").touch()
    repackager_env.highest_pts = 20000.0
    repackager.reconnect()
    first = float(command_value(processes[-1].command, "-output_ts_offset"))

    repackager_env.highest_pts = None
    repackager.reconnect()
    second = float(command_value(processes[-1].command, "-output_ts_offset"))
    assert second == pytest.approx(first)
    repackager.stop()


def test_reconnect_escalates_to_deep_retry(repackager_env, playlist_request, processes, monkeypatch):
    monkeypatch.setattr(Stream_repackager_ffmpeg, "max_quick_retries", 1)
    new_request = Playlist_request(
        url="https://cdn.example.com/new/master.m3u8",
        cookies_header="sid=xyz",
        all_headers={},
    )
    reacquired = []

    def reacquire_request():
        reacquired.append(1)
        return new_request

    repackager = Stream_repackager_ffmpeg(
        "game1", playlist_request, reacquire_request=reacquire_request
    )
    repackager.reconnect()
    assert reacquired == []
    repackager.reconnect()
    assert reacquired == [1]
    assert repackager.playlist_request is new_request
    repackager.stop()


def test_deep_restart_failure_keeps_request(repackager_env, playlist_request, processes, monkeypatch):
    monkeypatch.setattr(Stream_repackager_ffmpeg, "max_quick_retries", 0)

    def reacquire_request():
        raise RuntimeError("site down")

    repackager = Stream_repackager_ffmpeg(
        "game1", playlist_request, reacquire_request=reacquire_request
    )
    result = repackager.reconnect()
    assert result is False
    assert repackager.playlist_request is playlist_request
    repackager.stop()


def test_reconnect_without_hook_returns_false(repackager_env, playlist_request, processes, monkeypatch):
    monkeypatch.setattr(Stream_repackager_ffmpeg, "max_quick_retries", 0)
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    result = repackager.reconnect()
    assert result is False
    repackager.stop()


def test_stop_terminates_ffmpeg_and_removes_files(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    process = processes[-1]
    repackager.stop()
    assert process.terminate_calls == 1
    assert not repackager.output_dir.exists()


def test_finish_calls_on_finished(repackager_env, playlist_request, processes):
    finished = []
    repackager = Stream_repackager_ffmpeg(
        "game1", playlist_request, on_finished=lambda: finished.append(1)
    )
    repackager.finish()
    assert finished == [1]


def test_is_healthy_false_when_process_dead(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    processes[-1].returncode = 1
    assert repackager.is_healthy() is False
    repackager.stop()


def test_is_healthy_false_when_playlist_stalled(repackager_env, playlist_request, processes, monkeypatch):
    monkeypatch.setattr(Stream_repackager_ffmpeg, "stall_timeout", 5)
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    write_playlist(repackager.output_dir, [1])
    old_time = time.time() - 60
    os.utime(repackager.output_dir / "index.m3u8", (old_time, old_time))
    assert repackager.is_healthy() is False
    repackager.stop()


def test_is_healthy_true_for_fresh_stream(repackager_env, playlist_request, processes):
    repackager = Stream_repackager_ffmpeg("game1", playlist_request)
    write_playlist(repackager.output_dir, [1])
    assert repackager.is_healthy() is True
    repackager.stop()


def wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def fast_monitor(monkeypatch):
    monkeypatch.setattr(Stream_repackager_ffmpeg, "check_interval", 0.05)
    monkeypatch.setattr(Stream_repackager_ffmpeg, "min_success_duration", 0)


def test_on_stable_fires_once_per_stable_run(repackager_env, playlist_request, processes, fast_monitor):
    stable = []
    repackager = Stream_repackager_ffmpeg(
        "game1", playlist_request, on_stable=lambda: stable.append(1)
    )
    assert wait_for(lambda: len(stable) == 1)
    time.sleep(0.3)
    repackager.stop()
    assert len(stable) == 1


def test_on_stable_refires_after_new_start(repackager_env, playlist_request, processes, fast_monitor):
    stable = []
    repackager = Stream_repackager_ffmpeg(
        "game1", playlist_request, on_stable=lambda: stable.append(1)
    )
    assert wait_for(lambda: len(stable) == 1)
    repackager.reconnect()
    assert wait_for(lambda: len(stable) == 2)
    repackager.stop()
    assert len(stable) == 2


def test_on_stable_does_not_fire_while_unhealthy(repackager_env, playlist_request, processes, fast_monitor, monkeypatch):
    monkeypatch.setattr(Stream_repackager_ffmpeg, "startup_grace", 0)
    stable = []
    repackager = Stream_repackager_ffmpeg(
        "game1", playlist_request, on_stable=lambda: stable.append(1)
    )
    time.sleep(0.3)
    repackager.stop()
    assert stable == []


def test_on_stable_failure_does_not_break_repackager(repackager_env, playlist_request, processes, fast_monitor):
    def broken_callback():
        raise RuntimeError("boom")

    repackager = Stream_repackager_ffmpeg(
        "game1", playlist_request, on_stable=broken_callback
    )
    write_playlist(repackager.output_dir, [1])
    time.sleep(0.3)  # multiple monitor ticks elapse despite the broken callback
    assert repackager.is_healthy() is True
    repackager.stop()