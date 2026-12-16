from pathlib import Path
from flask import Flask, Response, request,send_file
from .plugins import *
import os
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from .game_data import *
from .game_data import SCHEDULE_STORE
from .schedule_updater import Daily_schedule_updater
from .tvheadend import Tvheadend_epg_pusher

app = Flask(__name__)


def _parse_schedule_time(value) -> datetime | None:
    """Parse a schedule time string; naive values are treated as UTC."""
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class Stream_coordinator:
    def __init__(self):
        self.streams: dict[str, Site_plugin] = {}
        self.lock = threading.Lock()
    def add_stream(self,stream_id: str, stream: Site_plugin):
        with self.lock:
            if not stream_id in self.streams:
                self.streams[stream_id] = stream

    def get_or_create_stream(self, game: Game) -> Site_plugin:
        """The coordinator's plugin for a game; created and registered on first use."""
        existing = self.streams.get(game.id)
        if existing is not None:
            return existing
        print(f"Creating plugin instance for ({game.id})")
        stream = Crackstreams_gy(game)
        stream.on_finished = lambda stream_id=game.id: self.streams.pop(stream_id, None)
        self.add_stream(game.id, stream)
        return stream


COORDINATOR = Stream_coordinator()

def send_stream_not_ready():
    """Retryable 503: no video until the source stream is recognized and downloading."""
    return Response(
        "stream not ready",
        status=503,
        headers={"Retry-After": "5"},
    )

@app.get("/<string:sport>/<int:channel_index>")
async def restream(sport: str, channel_index: int):
    if request.method == "HEAD":
        return Response(status=200, mimetype="application/vnd.apple.mpegurl")

    try:
        game_data_manager = Game_data_manager(sport,channel_index)
        print("Getting active game...")
        game = game_data_manager.nearest_game
        print(f"{game.team_1} are playing {game.team_2} at {game.time_start}")
        active_team = game.team_1
        print(game.id)

        stream = COORDINATOR.get_or_create_stream(game)
        playlist = await stream.get_playlist_local()
        if playlist is None:
            return send_stream_not_ready()
        return Response(
            playlist,
            mimetype="application/vnd.apple.mpegurl"
        )

    except Exception as e:
        print(f"ERROR: {e}")
        traceback.print_exception(e)
        return Response("Not Found", status=503)


@app.get("/development")
async def development():
    if request.method == "HEAD":
        return Response(status=200, mimetype="application/vnd.apple.mpegurl")
    if not "development" in COORDINATOR.streams:
        COORDINATOR.add_stream("development",
            Crackstreams_gy(
                game=Game(
                    "development",
                    "development",
                    "NFL",
                    "Network",
                    "time_1",
                    "time_2",
                    "development"
                )
            )
        )
    local_playlist = await COORDINATOR.streams["development"].get_playlist_local()
    if local_playlist is None:
        return send_stream_not_ready()
    return Response(
        local_playlist,
        mimetype="application/vnd.apple.mpegurl"
    )


@app.get("/playlist/<string:stream_id>/segments/<string:segment_id>.ts")
def serve_segment(stream_id: str, segment_id: str):
    stream = COORDINATOR.streams.get(stream_id)
    repackager = stream.get_repackager() if stream is not None else None
    if repackager is None:
        return Response(status=404)
    return repackager.serve_segment(segment_id)


def get_stream_repackager(stream_id: str):
    stream = COORDINATOR.streams.get(stream_id)
    if stream is None:
        return None
    return stream.get_repackager()


@app.get("/source_playlist/<string:stream_id>")
def source_playlist(stream_id: str):
    repackager = get_stream_repackager(stream_id)
    if repackager is None:
        return Response(status=404)
    playlist = repackager.build_source_playlist()
    if playlist is None:
        return Response("source playlist unavailable", status=502)
    return Response(playlist, mimetype="application/vnd.apple.mpegurl")


@app.get("/source_segment/<string:stream_id>/<string:segment_key>")
def source_segment(stream_id: str, segment_key: str):
    repackager = get_stream_repackager(stream_id)
    if repackager is None:
        return Response(status=404)
    body = repackager.fetch_source_segment(segment_key)
    if body is None:
        return Response(status=502)
    segment = extract_ts_from_png_body(body)
    if segment is None:
        repackager.dump_failed_segment(body)
        return Response(status=502)
    return Response(segment, mimetype="video/mp2t")


@app.route("/development.xml",methods=["GET"])
def get_development_epg():
    EPG_FILE_PATH = Path(__file__).resolve().parent / "data/development.xml"
    if not os.path.exists(EPG_FILE_PATH):
        return Response("<tv></tv>", mimetype="application/xml"), 404

    return send_file(EPG_FILE_PATH, mimetype="application/xml")

@app.route("/development.m3u", methods=["GET"])
def get_development_channels_m3u():
    m3u_path = Path(__file__).resolve().parent / "data/development.m3u"
    if not os.path.exists(m3u_path):
        return Response("#EXTM3U\n", mimetype="audio/x-mpegurl"), 404
    return send_file(m3u_path, mimetype="audio/x-mpegurl")

@app.route("/epg.xml", methods=["GET"])
def get_epg():
    EPG_FILE_PATH = Path(__file__).resolve().parent / "data/epg.xml"
    if not os.path.exists(EPG_FILE_PATH):
        return Response("<tv></tv>", mimetype="application/xml"), 404

    return send_file(EPG_FILE_PATH, mimetype="application/xml")

@app.route("/m3u/<string:m3u_file>", methods=["GET"])
def get_channels_m3u(m3u_file: str):
    m3u_path = Path(__file__).resolve().parent / f"data/{m3u_file}"
    if not os.path.exists(m3u_path):
        return Response("#EXTM3U\n", mimetype="audio/x-mpegurl"), 404
    return send_file(m3u_path, mimetype="audio/x-mpegurl")


class Channel_pre_warmer:
    """Starts stream detection before any client asks for it.

    The restream route cold-starts detection on the first request; streaming
    sites list games only minutes before tipoff and some providers hand back
    playlist URLs that need retries, so the first viewer can wait many minutes
    behind 503s. The pre-warmer walks the schedule every cycle, finds channels
    whose game is inside its setup window, and runs the same plugin setup the
    route would — so by the time a client connects, detection is underway or
    done.
    """

    def __init__(self, coordinator: Stream_coordinator, interval_seconds: float = 60.0):
        self.coordinator = coordinator
        self.interval_seconds = interval_seconds
        self.search_time = datetime.now(timezone.utc)
        self._thread: threading.Thread | None = None

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def _run_loop(self):
        while True:
            self.search_time = datetime.now(timezone.utc)
            try:
                self.warm_all_channels()
            except Exception as e:
                print(f"pre-warm cycle failed: {e}")
            time.sleep(self.interval_seconds)

    def warm_all_channels(self):
        schedule = get_schedule()
        for sport, sport_data in schedule.items():
            for channel_index in sport_data["channels"]:
                self.warm_channel(sport, channel_index)
        self.remove_finished_streams()

    def warm_channel(self, sport: str, channel_index: str):
        channel = get_schedule()[sport]["channels"][channel_index]
        if not any(
            self._game_window_is_open(game, self.search_time)
            for game in channel.get("games", [])
        ):
            return
        game = Game_data_manager(sport, channel_index, search_time=self.search_time).nearest_game
        stream = self.coordinator.get_or_create_stream(game)
        stream.start()

    @staticmethod
    def _game_window_is_open(game: dict, now: datetime) -> bool:
        """Mirror Site_plugin._is_setup_window_open for a raw schedule entry."""
        time_end = _parse_schedule_time(game.get("time_end"))
        if time_end is not None and now >= time_end:
            return False
        time_start = _parse_schedule_time(game.get("time_start"))
        if time_start is not None and now < time_start - timedelta(
            seconds=Site_plugin.setup_pre_roll
        ):
            return False
        return True

    def remove_finished_streams(self):
        """Drop plugins whose game ended and that never reached the repackager.

        Plugins that made it to a repackager remove themselves through
        on_finished when the game ends; this catches the stuck ones (failed
        detection, closed window) so the coordinator doesn't accumulate dead
        entries. Unparseable end times (e.g. the /development plugin) are kept.
        """
        now = self.search_time
        for stream_id, stream in list(self.coordinator.streams.items()):
            if stream.get_repackager() is not None:
                continue
            time_end = _parse_schedule_time(stream.game.time_end)
            if time_end is None:
                continue
            if now >= time_end:
                print(f"removing finished stream {stream_id}")
                self.coordinator.streams.pop(stream_id, None)


def start_server():
    Channel_pre_warmer(COORDINATOR).start()
    Daily_schedule_updater(SCHEDULE_STORE, epg_pusher=Tvheadend_epg_pusher()).start()
    app.run(host="0.0.0.0", port=8900, threaded=True)