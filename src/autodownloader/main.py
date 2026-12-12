import re
from playwright.sync_api import sync_playwright,Page,Browser,Request
from dataclasses import dataclass
import subprocess
import time
import requests
import streamlink
from streamlink import Streamlink
from streamlink.stream.hls import MuxedHLSStream
from pathlib import Path
from flask import Flask, Response, request,send_file,stream_with_context
from streamlink.stream.stream import Stream
from .plugins import *
from .stream_detector import detect_stream_sync
import os
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from functools import cached_property
import json
from zoneinfo import ZoneInfo
from .constants import Constants
from enum import StrEnum
import threading
import queue
import logging
app = Flask(__name__)
from urllib.parse import urljoin
from typing import ClassVar
import traceback
from typing import ClassVar
import shutil
from .game_data import *

#logging.basicConfig(level=logging.DEBUG)
#logger=logging.getLogger("streamlink")
#logger.setLevel(logging.DEBUG)



def attempt_function(function: callable,arguments: dict = {},num_retries: int = 10,sleep_time: int = 0):
        attempts = 1
        while attempts <= num_retries:
            try:
                function_return = function(**arguments)
                return function_return
            except Exception as e:
                print(f"Error: {e} \nAttempt {attempts} of {num_retries} failed. Retrying...")
                attempts += 1
                if attempts > num_retries:
                    raise RuntimeError("Maximum number of retries reached")
                else:
                    time.sleep(sleep_time)


class Stream_manager:
    def __init__(self,game_page_url: str, stream_id: str | None = None, m3u8_link: Playlist_request = None):
        self.game_page_url = game_page_url
        self.stream_id = stream_id or game_page_url
        self.initialize_m3u8_variables(m3u8_link)
        self.initialize_stream_variables()
        self.initialize_session()
        self.initialize_threading()
        self.initialize_stream_repackager()

    def initialize_stream_repackager(self):
        self.stream_repackager = Stream_repackager_ffmpeg(self.stream_id,playlist_request=self.m3u8_link)
        
    def initialize_m3u8_variables(self,m3u8_link: Playlist_request):
        self.m3u8_link = m3u8_link if m3u8_link is not None else self.get_m3u8_link()
        self.update_hls_url()
    def initialize_stream_variables(self):
        self.stream_fd: dict[str,StreamIO] = {}
        self.cached_streams: dict[str,str] | None = None
        self.streaming = False
    def initialize_session(self):
        session = self.session = Streamlink()
        session.set_option("hls-live-restart",True)
        session.set_option("hls-playlist-reload-attempts",5)
        session.set_option("http-headers",self.m3u8_link.all_headers)
        
    def initialize_threading(self):
        self.lock = threading.Lock()
        self.warmer_thread = warmer_thread = threading.Thread(target=self.warm_stream, daemon=True)
        warmer_thread.start()
    def stop_threading(self):
        if self.warmer_thread and self.warmer_thread.is_alive():
            self.warmer_thread.join(timeout=2)
    def get_m3u8_link(self) -> Playlist_request:
        return detect_stream_sync(self.game_page_url)
    def update_hls_url(self):
        m3u8_url = self.m3u8_link.url
        self.hls_url = m3u8_url if m3u8_url.startswith("hls://") else f"hls://{m3u8_url}"

    def update_cached_streams(self):
        streams = self.session.streams(self.hls_url)
        with self.lock:
            self.cached_streams = streams
    def warm_stream(self):
        while True:
            with self.lock:
                if self.streaming:
                    break
            try:
                self.update_cached_streams()
                time.sleep(5)
            except Exception as e:
                print(e)
                self.get_m3u8_link()
                self.update_hls_url()

    def open_stream(self,quality: str):
        self.stream_fd[quality] = self.cached_streams[quality].open()

    def close_stream(self,quality: str):
        if quality in self.stream_fd:
            http_timeout = self.session.get_option("http-timeout")
            stream_timeout = self.session.get_option("stream-timeout")
            self.session.set_option("http-timeout", 5)
            self.session.set_option("stream-timeout", 5)
            self.stream_fd[quality].close()
            self.session.set_option("http-timeout", http_timeout)
            self.session.set_option("stream-timeout", stream_timeout)
        else:
            print(f"'{quality}' not in open stream set. Skipping...")

    def close_all_streams(self):
        for stream_qualtiy in self.stream_fd:           
            self.close_stream(stream_qualtiy)
        self.streaming = False
        print("All streams closed")

    def get_stream_chunk(self,quality: str,bytes: int = 64 * 1024):
        return self.stream_fd[quality].read(bytes)
    

class Stream_coordinator:
    def __init__(self):
        self.streams: dict[str, Site_plugin] = {}
        self.threads: dict[int,threading.Thread] = {}
        self.lock = threading.Lock()
    def add_stream(self,stream_id: str, stream: Site_plugin):
        with self.lock:
            if not stream_id in self.streams:
                self.streams[stream_id] = stream


def no_game_m3u_playlist():
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        "#EXT-X-TARGETDURATION:10",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXTINF:10.0,",
        "http://192.168.50.109:8900/unavailable.ts"
    ]
    return "\n".join(lines)
    

COORDINATOR = Stream_coordinator()

@app.get("/<string:sport>/<int:channel_index>")
async def restream(sport: str, channel_index: int):
    if request.method == "HEAD":
        return Response(status=200, mimetype="application/vnd.apple.mpegurl")

    #return send_seed_video()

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
        #COORDINATOR.add_stream("development",
            #Development("https://crackstreams.mx/stream/nfl-network")
            #Development("https://crackstreams.mx/stream/new-york-knicks-vs-indiana-pacers")
        #COORDINATOR.add_stream_manager(Stream_manager("dev","https://tvsportslive.fr/69371-2/"))
        #)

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


def send_seed_video() -> Response:
    return Response(
            no_game_m3u_playlist(),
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




######### Archived ##########
@app.get("/segments/<string:stream_id>/<string:segment>.ts")
def stream_segment(stream_id:str, segment:str):
    print(f"Incoming Range: {request.headers.get('Range')}")
    print(f"Fetching segment {segment}")
    original_segment_url = COORDINATOR.get_original_segment_url(stream_id,segment)
    print(f"Original segment:\n{original_segment_url}")
    headers = COORDINATOR.stream_managers[stream_id].m3u8_link.all_headers
    range_header = request.headers.get("Range")   # what ffmpeg asked for
    headers = dict(headers)                       # copy the stored headers
    if range_header:
        headers["Range"] = range_header          

    response = requests.get(
        original_segment_url,
        headers = headers,
        stream=True
    )
    print(f"Range sent to CDN: {headers.get('Range')}")
    print(f"CDN status: {response.status_code}")
    response.raise_for_status()
    print(f"Recieved segment ({response.elapsed})")

 # pass it on to the CDN

    content_type = response.headers.get("Content-Type", "video/mp2t")
    if content_type.startswith("image/"):
        content_type = "video/mp2t"
    out_headers = {"Content-Type": content_type}
    for name in ("Content-Range", "Accept-Ranges"):
        if name in response.headers:
            out_headers[name] = response.headers[name]


    return Response(
        stream_with_context(response.iter_content(chunk_size=64 * 1024)),
        status=response.status_code,
        headers=out_headers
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
  
def is_recording_request(user_agent: str) -> bool:
    return "JELLYFIN-SERVER" in user_agent.upper()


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
    #pass
    app.run(host="0.0.0.0", port=8900, threaded=True)