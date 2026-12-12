from pathlib import Path
from flask import Flask, Response, request,send_file
from .plugins import *
import os
import threading
import traceback
from .game_data import *

app = Flask(__name__)


class Stream_coordinator:
    def __init__(self):
        self.streams: dict[str, Site_plugin] = {}
        self.lock = threading.Lock()
    def add_stream(self,stream_id: str, stream: Site_plugin):
        with self.lock:
            if not stream_id in self.streams:
                self.streams[stream_id] = stream


COORDINATOR = Stream_coordinator()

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
               
        if not game.id in COORDINATOR.streams:
            print(f"Creating plugin instance for ({game.id})")
            stream = Crackstreams_gy(game)
            stream.on_finished = lambda stream_id=game.id: COORDINATOR.streams.pop(stream_id, None)
            print(f"Creating plugin instance for ({game.id})")
            COORDINATOR.add_stream(game.id,stream)

        playlist = await COORDINATOR.streams[game.id].get_playlist_local()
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


def read_file_chunks(path):
    with open(path, "rb") as f:
        while chunk := f.read(188*100):
            yield chunk

def send_no_stream_available():
    for chunk in read_file_chunks("slate.ts"):
        yield chunk

@app.get("/unavailable.ts")
def no_stream_available():
    return Response(
        send_no_stream_available(),
        headers={"Content-Type": "video/mp2t"}
    )

slate_segment_count = 360  # one hour of 10s segments, cycled by index

def read_slate_segment(index: int):
    segment_path = Path("slate_segments") / f"seg_{index % slate_segment_count:05d}.ts"
    if not segment_path.is_file():
        segment_path = Path("slate.ts")
    yield from read_file_chunks(str(segment_path))

@app.get("/unavailable/<int:index>.ts")
def unavailable_segment(index: int):
    return Response(
        read_slate_segment(index),
        headers={"Content-Type": "video/mp2t"}
    )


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


def start_server():
    app.run(host="0.0.0.0", port=8900, threaded=True)