import subprocess

import pytest

from autodownloader.tvheadend import Tvheadend_epg_pusher


def test_push_pipes_the_epg_file_into_the_ssh_command(tmp_path, monkeypatch):
    epg_file = tmp_path / "epg.xml"
    epg_file.write_bytes("<tv></tv>".encode())

    recorded = {}

    def fake_run(command, **kwargs):
        recorded["command"] = command
        recorded["kwargs"] = kwargs

    monkeypatch.setattr("autodownloader.tvheadend.subprocess.run", fake_run)

    pusher = Tvheadend_epg_pusher(
        epg_file=epg_file,
        ssh_target="jmbraun@192.168.50.112",
        socket_path="/var/lib/tvheadend/epggrab/xmltv.sock",
    )
    pusher.push()

    assert recorded["command"] == [
        "ssh",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "jmbraun@192.168.50.112",
        "nc -N -U /var/lib/tvheadend/epggrab/xmltv.sock",
    ]
    assert recorded["kwargs"]["input"] == b"<tv></tv>"
    assert recorded["kwargs"]["check"] is True
    assert recorded["kwargs"]["timeout"] == Tvheadend_epg_pusher.PUSH_TIMEOUT_SECONDS


def test_push_raises_when_the_ssh_command_fails(tmp_path, monkeypatch):
    epg_file = tmp_path / "epg.xml"
    epg_file.write_bytes(b"<tv></tv>")

    def failing_run(command, **kwargs):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr("autodownloader.tvheadend.subprocess.run", failing_run)

    pusher = Tvheadend_epg_pusher(epg_file=epg_file)

    with pytest.raises(subprocess.CalledProcessError):
        pusher.push()


def test_default_pusher_targets_the_tvheadend_host():
    pusher = Tvheadend_epg_pusher()

    assert pusher.ssh_target == "jmbraun@192.168.50.112"
    assert pusher.socket_path == "/var/lib/tvheadend/epggrab/xmltv.sock"
    assert pusher.epg_file.name == "epg.xml"