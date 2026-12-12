from playwright.async_api import Page
from playwright.sync_api import sync_playwright
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import ClassVar
from urllib.parse import urljoin
import asyncio
import json
from pathlib import Path
from .game_data import Game
import shutil
import subprocess
import re
import hashlib
from flask import Response
import requests
import threading
import time

from .stream_detector import (
    Playlist_request,
    Stream_detector,
    Stream_not_found,
    build_headers_str,
    clean_headers,
    detect_stream_sync,
    get_playlist_request,
    launch_browser_page,
    resolve_browser_env,
)

def read_file_chunks(path):
    with open(path, "rb") as f:
        while chunk := f.read(188*100):
            yield chunk

def extract_embed_urls(html: str) -> list[str]:
    """Pull provider URLs out of an nfl99-style event page (allStreams JS array)."""
    match = re.search(r"allStreams\s*=\s*(\[[\s\S]*?\])\s*;", html)
    if match is None:
        return []
    try:
        entries = json.loads(match.group(1))
    except json.JSONDecodeError:
        return []
    urls = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        value = entry.get("value")
        if isinstance(value, str) and value.startswith("http"):
            urls.append(value)
    return urls

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
TS_SYNC_BYTE = 0x47
TS_PACKET_SIZE = 188
MIN_TS_SYNC_RATIO = 0.9
TS_ALIGNMENT_SEARCH_LIMIT = 65536


def decode_png_to_pixels(png_body: bytes) -> bytes | None:
    """Render PNG bytes to raw RGB24 pixels with ffmpeg's image decoder."""
    try:
        process = subprocess.run(
            [
                "ffmpeg", "-loglevel", "error",
                "-f", "image2pipe", "-i", "pipe:0",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
            ],
            input=png_body,
            capture_output=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        return None
    if process.returncode != 0 or not process.stdout:
        return None
    return process.stdout


def _is_ts_sync_at(data: bytes, offset: int) -> bool:
    step = TS_PACKET_SIZE
    return (
        data[offset] == TS_SYNC_BYTE
        and data[offset + step] == TS_SYNC_BYTE
        and data[offset + 2 * step] == TS_SYNC_BYTE
    )


def _ts_sync_ratio(data: bytes, offset: int) -> float:
    step = TS_PACKET_SIZE
    packets = (len(data) - offset) // step
    if packets <= 0:
        return 0.0
    hits = sum(1 for index in range(packets) if data[offset + index * step] == TS_SYNC_BYTE)
    return hits / packets


def find_ts_alignment(data: bytes) -> int | None:
    """Offset of the first MPEG-TS packet sync that verifies across all data.

    The 90% ratio gate over thousands of 188-byte packets makes accidental
    matches (noise, compressed image data) impossible to pass.
    """
    limit = max(min(len(data) - 3 * TS_PACKET_SIZE, TS_ALIGNMENT_SEARCH_LIMIT), 0)
    for offset in range(limit):
        if not _is_ts_sync_at(data, offset):
            continue
        if _ts_sync_ratio(data, offset) >= MIN_TS_SYNC_RATIO:
            return offset
    return None


def extract_ts_from_png_body(body: bytes) -> bytes | None:
    """Clean MPEG-TS bytes from a source segment body, or None if unrecoverable.

    Accepts plain TS (trimmed to whole packets) and TS buried in PNG pixel
    data (the CDN disguise: a KWP1-prefixed TS stream rendered as image
    pixels); rejects anything else, including error pages.
    """
    if body[:8] == PNG_SIGNATURE:
        pixels = decode_png_to_pixels(body)
        if pixels is None:
            return None
        offset = find_ts_alignment(pixels)
        if offset is None:
            return None
        payload = pixels[offset:]
    else:
        offset = find_ts_alignment(body)
        if offset is None:
            return None
        payload = body[offset:]
    return payload[: len(payload) // TS_PACKET_SIZE * TS_PACKET_SIZE]


def _is_master_playlist(text: str) -> bool:
    return "#EXT-X-STREAM-INF" in text


def _first_variant_url(text: str, playlist_url: str) -> str | None:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF"):
            continue
        for candidate in lines[index + 1:]:
            candidate = candidate.strip()
            if candidate and not candidate.startswith("#"):
                return urljoin(playlist_url, candidate)
    return None


def _source_segment_key(url: str) -> str:
    """Stable per-segment identity: the CDN object hash carried in the path."""
    basename = url.split("?", 1)[0].rsplit("/", 1)[-1]
    return basename.split("~", 1)[0] or basename


def rewrite_source_playlist(
    text: str, playlist_url: str, stream_id: str, host_address: str
) -> tuple[str, list[tuple[str, str]]] | None:
    """Point every segment URI at the local unwrap proxy.

    Returns (playlist_text, [(key, source_url), ...]), or None when the
    playlist carries no segment URIs. Keys are collision-proof: if two source
    URLs yield the same key the whole playlist falls back to opaque per-URL
    tokens, so the proxy can never serve one segment's bytes for another's
    URL no matter how the CDN URL shape changes.
    """
    lines = text.splitlines()
    source_uris: dict[int, str] = {}
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            source_uris[index] = urljoin(playlist_url, stripped)
    if not source_uris:
        return None
    keys = {index: _source_segment_key(url) for index, url in source_uris.items()}
    if len(set(keys.values())) != len(keys):
        keys = {
            index: hashlib.sha1(url.encode()).hexdigest()[:16]
            for index, url in source_uris.items()
        }
    assignments = [(keys[index], source_uris[index]) for index in sorted(source_uris)]
    proxy_root = f"{host_address}/source_segment/{stream_id}"
    output_lines = [
        f"{proxy_root}/{keys[index]}" if index in keys else line
        for index, line in enumerate(lines)
    ]
    return "\n".join(output_lines), assignments

class Stream_repackager(ABC):
    segment_parent_dir: ClassVar[Path] = Path("/dev/shm/sportstream")
    host_address: ClassVar[str] = "http://192.168.50.109:8900"
    slate_segment_duration: ClassVar[float] = 10.0
    slate_playlist_window: ClassVar[int] = 6

    @classmethod
    def build_unavailable_playlist(cls) -> str:
        """Rolling live playlist over the waiting-slate segments.

        Each window entry points at its own slate segment file (URLs are
        absolute segment indices; the server cycles them through the files
        on disk). Consecutive files carry continuous timestamps, so players
        see a healthy live stream that never stalls — even while detection
        or reconnection runs for minutes. Repeating one identical file would
        restart the timeline on every fetch and wedge the player.
        """
        current_index = int(time.time() // cls.slate_segment_duration)
        first_index = current_index - cls.slate_playlist_window + 1
        lines = [
            "#EXTM3U",
            "#EXT-X-VERSION:3",
            f"#EXT-X-TARGETDURATION:{int(cls.slate_segment_duration)}",
            f"#EXT-X-MEDIA-SEQUENCE:{first_index}",
        ]
        for index in range(first_index, current_index + 1):
            lines.append(f"#EXTINF:{cls.slate_segment_duration},")
            lines.append(f"{cls.host_address}/unavailable/{index}.ts")
        return "\n".join(lines)

    @abstractmethod
    def playlist(self):
        pass

class Stream_repackager_ffmpeg(Stream_repackager):
    segment_parent_dir: ClassVar[Path] = Path("/dev/shm/sportstream")
    host_address: ClassVar[str] = "http://192.168.50.109:8900"
    check_interval: ClassVar[float] = 5
    stall_timeout: ClassVar[float] = 25
    startup_grace: ClassVar[float] = 20
    max_quick_retries: ClassVar[int] = 3
    min_success_duration: ClassVar[float] = 120
    deep_retry_backoff: ClassVar[float] = 30
    max_deep_retry_backoff: ClassVar[float] = 300
    dump_cooldown: ClassVar[float] = 300
    dump_file_limit: ClassVar[int] = 5
    source_segment_key_limit: ClassVar[int] = 50
    pts_anchor: ClassVar[float] = 10000.0

    def __init__(
        self,
        stream_id: str,
        playlist_request: Playlist_request,
        reacquire_request: Callable[[], Playlist_request] | None = None,
        stop_after: datetime | None = None,
        on_finished: Callable[[], None] | None = None,
        on_stable: Callable[[], None] | None = None,
    ):
        self.initialize_state_vars()
        self.stream_id = stream_id
        self.playlist_request = playlist_request
        self._reacquire_request = reacquire_request
        self._stop_after = stop_after
        self._on_finished = on_finished
        self._on_stable = on_stable
        self.set_output_dir()
        self.start()

    def initialize_state_vars(self):
        self.ffmpeg = None
        self._lock = threading.RLock()
        self._monitor_thread = None
        self._stopping = False
        self._consecutive_failures = 0
        self._last_start_time = None
        self._deep_retry_backoff = 0
        self._stable_run_notified = False
        self._source_segment_urls: dict[str, str] = {}
        self._last_dump_time = 0.0
        self._pts_anchor_time = None

    def set_output_dir(self):
        self.output_dir = self.segment_parent_dir / f"{self.stream_id}/"

    def start(self):
        self.remove_files()
        with self._lock:
            self.ffmpeg = self._start_ffmpeg(start_number=self._get_minimum_start_number())
            self._last_start_time = time.monotonic()
        self._start_monitor()

    def stop(self):
        self._stopping = True
        with self._lock:
            self._terminate_ffmpeg()
            self.remove_files()

    def finish(self):
        self.stop()
        if self._on_finished is None:
            return
        try:
            self._on_finished()
        except Exception as e:
            print(f"[{self.stream_id}] on_finished callback failed: {e}")

    def remove_files(self):
        shutil.rmtree(self.output_dir, ignore_errors=True)

    def is_healthy(self) -> bool:
        return self._is_ffmpeg_alive() and not self._is_playlist_stalled()

    def reconnect(self) -> bool:
        self._dump_if_ffmpeg_rejected()
        with self._lock:
            if self._stopping:
                return False
            self._consecutive_failures += 1
            if self._consecutive_failures <= self.max_quick_retries:
                return self._quick_restart()
            return self._deep_restart()

    def _is_ffmpeg_alive(self) -> bool:
        return self.ffmpeg is not None and self.ffmpeg.poll() is None

    def _is_playlist_stalled(self) -> bool:
        playlist_path = self.output_dir / "index.m3u8"
        try:
            age = time.time() - playlist_path.stat().st_mtime
        except FileNotFoundError:
            return self._run_age() >= self.startup_grace
        except OSError:
            return False
        return age > self.stall_timeout

    def _run_age(self) -> float:
        if self._last_start_time is None:
            return float("inf")
        return time.monotonic() - self._last_start_time

    def _start_monitor(self):
        if self._monitor_thread is not None and self._monitor_thread.is_alive():
            return
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()

    def _monitor_loop(self):
        while not self._stopping:
            time.sleep(max(self.check_interval, self._deep_retry_backoff))
            if self._stopping:
                break
            if self._has_game_ended():
                print(f"[{self.stream_id}] game over, shutting down")
                self.finish()
                return
            if self.is_healthy():
                self._reset_failures_after_stable_run()
                continue
            self.reconnect()

    def _reset_failures_after_stable_run(self):
        if self._run_age() < self.min_success_duration:
            return
        self._consecutive_failures = 0
        if self._stable_run_notified:
            return
        self._stable_run_notified = True
        if self._on_stable is None:
            return
        try:
            self._on_stable()
        except Exception as e:
            print(f"[{self.stream_id}] on_stable callback failed: {e}")

    def _has_game_ended(self) -> bool:
        if self._stop_after is None:
            return False
        stop_after = self._stop_after
        if stop_after.tzinfo is None:
            stop_after = stop_after.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) >= stop_after

    def _quick_restart(self) -> bool:
        print(f"[{self.stream_id}] quick restart ({self._consecutive_failures}/{self.max_quick_retries})")
        return self._restart_ffmpeg(self.playlist_request)

    def _deep_restart(self) -> bool:
        if self._reacquire_request is None:
            print(f"[{self.stream_id}] no reconnect hook available; cannot re-detect stream")
            return False
        print(f"[{self.stream_id}] deep restart: re-detecting stream")
        try:
            new_request = self._reacquire_request()
        except Exception as e:
            print(f"[{self.stream_id}] deep restart failed to re-detect: {e}")
            self._increase_deep_retry_backoff()
            return False
        print(f"[{self.stream_id}] deep restart detected: {new_request.url}")
        if self._restart_ffmpeg(new_request):
            self.playlist_request = new_request
            self._consecutive_failures = 0
            self._deep_retry_backoff = 0
            return True
        self._increase_deep_retry_backoff()
        return False

    def _increase_deep_retry_backoff(self):
        if self._deep_retry_backoff == 0:
            self._deep_retry_backoff = self.deep_retry_backoff
        else:
            self._deep_retry_backoff = min(self._deep_retry_backoff * 2, self.max_deep_retry_backoff)

    def _restart_ffmpeg(self, playlist_request: Playlist_request) -> bool:
        with self._lock:
            if self._stopping:
                return False
            self._terminate_ffmpeg()
            self.ffmpeg = self._start_ffmpeg(start_number=self._get_minimum_start_number())
            self._last_start_time = time.monotonic()
            return self.ffmpeg is not None

    def _terminate_ffmpeg(self):
        if self.ffmpeg is None:
            print(f"ffmpeg not started for stream id {self.stream_id}")
            return
        self.ffmpeg.terminate()
        try:
            self.ffmpeg.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.ffmpeg.kill()
        self.ffmpeg = None

    def _get_next_segment_number(self) -> int:
        highest = 0
        for filepath in self.output_dir.glob("seg_*.ts"):
            match = re.search(r"seg_(\d+)\.ts", filepath.name)
            if match:
                highest = max(highest, int(match.group(1)))
        return highest + 1

    def _get_minimum_start_number(self) -> int:
        """Start above every media sequence a slate playlist can show.

        Live playlists must never decrease their media sequence, so the real
        stream begins above the slate's current window to keep the
        slate -> stream switch monotonic for players.
        """
        current_slate_index = int(time.time() // Stream_repackager.slate_segment_duration)
        slate_floor = current_slate_index + Stream_repackager.slate_playlist_window + 1
        return max(self._get_next_segment_number(), slate_floor)

    def _output_ts_offset(self) -> float:
        """PTS offset that keeps the player timeline advancing across restarts.

        ffmpeg normalizes input timestamps to ~0, so -output_ts_offset
        effectively sets the absolute output start. Anchoring far above the
        slate's maximum PTS (~3601) makes the slate -> stream handoff a
        forward jump, and advancing the anchor with real time keeps later
        restarts monotonic too. ffmpeg silently ignores negative offsets, so
        this value must never go negative.
        """
        if self._pts_anchor_time is None:
            self._pts_anchor_time = time.monotonic()
        elapsed = time.monotonic() - self._pts_anchor_time
        return max(0.0, self.pts_anchor + elapsed)

    def _start_ffmpeg(self, start_number: int = 1) -> subprocess.Popen:
        self._stable_run_notified = False
        output_dir = Path(self.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        headers = dict(self.playlist_request.all_headers)         # copy, so the object's own dict isn't modified
        headers["Cookie"] = self.playlist_request.cookies_header.strip()
        header_string = "".join(f"{name}: {value}\r\n" for name, value in headers.items())


        command = [
            "ffmpeg", "-loglevel", "warning", "-y", "-nostdin",
            "-protocol_whitelist", "file,http,https,tcp,tls,crypto",
            "-allowed_extensions", "ALL",
            "-extension_picky", "0",
            "-headers", header_string,
            "-i", self.source_playlist_url(),
            "-c", "copy",
            "-output_ts_offset", f"{self._output_ts_offset():.3f}",
            "-f", "hls",
            "-hls_segment_type", "mpegts",
            "-hls_time", "6",
            "-hls_list_size", "10",
            "-hls_flags", "delete_segments+temp_file+omit_endlist",
            "-start_number", str(start_number),
            "-hls_segment_filename", str(self.output_dir / "seg_%08d.ts"),
            str(output_dir / "index.m3u8"),
        ]

        return subprocess.Popen(command)

    @property
    def playlist(self) -> str:
        playlist_ffmpeg = self.get_ffmpeg_playlist()
        if not playlist_ffmpeg:
            return self.build_unavailable_playlist()
        new_playlist_lines = []
        for line in playlist_ffmpeg:
            if self.is_segment_line(line):
                id = self.get_segment_id(line)
                new_playlist_lines.append(
                    f"{self.host_address}/playlist/{self.stream_id}/segments/{id}.ts"
                )
            else:
                new_playlist_lines.append(line.strip())
        playlist = "\n".join(new_playlist_lines)
        return playlist

    def is_segment_line(self,line: str) -> bool:
        return line.startswith("seg")
    def get_segment_id(self, line: str) -> str:
        pattern = r"seg_(\d+).ts$"
        match = re.search(pattern,line)
        if match:
            return match.group(1)

    def get_ffmpeg_playlist(self) -> list[str]:
        try:
            with open(self.output_dir / "index.m3u8", "r") as f:
                playlist = f.readlines()
        except (FileNotFoundError, OSError):
            return []
        return playlist

    def serve_segment(self,segment_id: str):
        filepath = self.output_dir / f"seg_{segment_id}.ts"
        if not filepath.is_file():
            return Response(status=404)
        return Response(
            read_file_chunks(filepath),
            headers={"Content-Type": "video/mp2t"}
        )

    @property
    def dump_dir(self) -> Path:
        return self.segment_parent_dir / "dumps"

    def source_playlist_url(self) -> str:
        return f"{self.host_address}/source_playlist/{self.stream_id}"

    def source_segment_url(self, segment_key: str) -> str | None:
        with self._lock:
            return self._source_segment_urls.get(segment_key)

    def fetch_source_segment(self, segment_key: str) -> bytes | None:
        source_url = self.source_segment_url(segment_key)
        if source_url is None:
            return None
        return self._fetch_source_bytes(source_url, timeout=(5.0, 60.0))

    def build_source_playlist(self) -> str | None:
        """Fetch the live source playlist with segment URIs pointed at the unwrap proxy.

        ffmpeg consumes this in place of the CDN playlist, so every segment it
        downloads arrives already stripped of the CDN's PNG disguise.
        """
        text = self._fetch_source_text(self.playlist_request.url)
        if text is None:
            return None
        playlist_url = self.playlist_request.url
        if _is_master_playlist(text):
            variant_url = _first_variant_url(text, playlist_url)
            if variant_url is None:
                return None
            variant_text = self._fetch_source_text(variant_url)
            if variant_text is None:
                return None
            text, playlist_url = variant_text, variant_url
        rewritten = rewrite_source_playlist(text, playlist_url, self.stream_id, self.host_address)
        if rewritten is None:
            return None
        playlist, assignments = rewritten
        self._register_source_segments(assignments)
        return playlist

    def dump_failed_segment(self, body: bytes | None = None) -> None:
        """Keep a capped raw sample of a segment ffmpeg rejects for later analysis."""
        now = time.time()
        if now - self._last_dump_time < self.dump_cooldown:
            return
        if body is None:
            body = self._fetch_first_source_segment()
        if body is None:
            return
        self._last_dump_time = now
        try:
            self.dump_dir.mkdir(parents=True, exist_ok=True)
            path = self.dump_dir / f"{self.stream_id}_dump_{int(now)}.bin"
            path.write_bytes(body)
            self._prune_dumps()
            print(f"[{self.stream_id}] dumped rejected source segment: {path.name} ({len(body)} bytes)")
        except OSError as e:
            print(f"[{self.stream_id}] failed to write segment dump: {e}")

    def _dump_if_ffmpeg_rejected(self) -> None:
        process = self.ffmpeg
        if process is None or self._stopping:
            return
        returncode = process.poll()
        if returncode is None or returncode == 0:
            return
        self.dump_failed_segment()

    def _fetch_first_source_segment(self) -> bytes | None:
        playlist_url = self.playlist_request.url
        text = self._fetch_source_text(playlist_url)
        if text is None:
            return None
        for line in text.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                return self._fetch_source_bytes(urljoin(playlist_url, stripped))
        return None

    def _fetch_source_text(self, url: str) -> str | None:
        body = self._fetch_source_bytes(url)
        if body is None:
            return None
        return body.decode("utf-8", "replace")

    def _fetch_source_bytes(self, url: str, timeout: tuple[float, float] = (5.0, 30.0)) -> bytes | None:
        headers = dict(self.playlist_request.all_headers)
        cookie = self.playlist_request.cookies_header.strip()
        if cookie:
            headers["Cookie"] = cookie
        try:
            response = requests.get(url, headers=headers, timeout=timeout)
        except requests.RequestException as e:
            print(f"[{self.stream_id}] source request failed for {url}: {e}")
            return None
        if response.status_code != 200:
            print(f"[{self.stream_id}] source request for {url} returned {response.status_code}")
            return None
        return response.content

    def _register_source_segments(self, assignments: list[tuple[str, str]]) -> None:
        with self._lock:
            for key, url in assignments:
                self._source_segment_urls[key] = url
            for _ in range(len(self._source_segment_urls) - self.source_segment_key_limit):
                self._source_segment_urls.pop(next(iter(self._source_segment_urls)))

    def _prune_dumps(self) -> None:
        existing = sorted(self.dump_dir.glob(f"{self.stream_id}_dump_*.bin"), key=lambda path: path.name)
        for path in existing[:-self.dump_file_limit]:
            path.unlink(missing_ok=True)


class Stream_repackager_manual(Stream_repackager):
    def __init__(self,stream_id: str, playlist_request: Playlist_request):
        self._initialize_state_vars()
        self.stream_id = stream_id
        self.playlist_request = playlist_request
        self._set_output_dir()

    def playlist(self) -> str:
        pass

    def _initialize_state_vars(self):
        self._downloaded_segments = []

    def _set_output_dir(self):
        self.output_dir = self.segment_parent_dir / f"{self.stream_id}/"
    def start(self):
        segment_downloader = threading.Thread(target=self.update_local_stream_data,daemon=True)
        segment_downloader.start()

    def update_local_stream_data(self):
        site_playlist = self._get_site_playlist()
        new_segment_urls = self._get_new_segment_urls(site_playlist)
        segments_raw = self._download_segments(new_segment_urls)
        segments_ts = self._convert_segments_to_ts(segments_raw)
        self._save_segments(segments_ts)
        self._update_downloaded_segments_log(segments_ts)
        self._write_playlist_file()
        self._remove_old_segments()

    def _get_site_playlist(self) -> str:
        pass

    def _get_new_segment_urls(self,site_playlist: str) -> dict[int,str]:
        segment_urls = self._get_segment_urls(site_playlist)
        return segment_urls
    
    def _get_segment_urls(self,playlist: str) -> dict[int,str]:
        return Segment_url_retriever(playlist).get_segment_urls()

    def _download_segments(self,segment_urls: str) -> dict:
        pass

    def _convert_segments_to_ts(self,segments: dict) -> dict:
        return {segment: self._convert_segment_to_ts(video) for segment,video in segments.items()}

    def _convert_segment_to_ts(self,video_segment):
        pass

    def _save_segments(self,segments: dict):
        pass

    def _update_downloaded_segments_log(self,new_segments: dict):
        pass

    def _write_playlist_file(self):
        pass

    def _remove_old_segments(self):
        pass

class Segment_url_retriever:
    segment_id_identifier = "#EXT-X-MEDIA-SEQUENCE"
    segment_id_start_pos = len(segment_id_identifier) + 1

    def __init__(self,playlist: str):
        self.playlist = playlist.splitlines()

    def get_segment_urls(self) -> dict[int,str]:
        sequence_lines = self._get_sequence_lines()
        segment_urls = self._extract_segment_id_and_url(sequence_lines)
        return segment_urls

    def _get_sequence_lines(self) -> list[int]:
        sequence_lines = []
        for i,line in enumerate(self.playlist):
            if "EXT-X-MEDIA-SEQUENCE" in line:
                sequence_lines.append(i)
        return sequence_lines

    def _extract_segment_id_and_url(self,sequence_lines: list[int]) -> dict[int,str]:
        segments = {}
        for segment_line_num in sequence_lines:
            segment_line = self.playlist[segment_line_num]
            id = self._get_sequence_id(segment_line)
            url = self._get_segment_url(segment_line_num)
            segments[id] = url
        return segments

    def _get_sequence_id(self,id_line: str) -> int:
        return int(id_line[self.segment_id_start_pos:(len(id_line) + 1)])

    def _get_segment_url(self,segment_line_num: int) -> str:
        for i in range(segment_line_num,len(self.playlist)+1):
            line = self.playlist[i]
            if not line.strip().startswith("#"):
                return line.strip()

    def _get_url_lines(self) -> list[int]:
        url_lines = []
        for i,line in enumerate(self.playlist):
            if not line.startswith("#"):
                url_lines.append(i)
        return url_lines

def get_key_location(segment_urls: list[str]) -> dict[str,int]:
    pass
    
class Site_plugin(ABC):
    stream_detector_timeout: ClassVar[float] = 30
    setup_retry_delay: ClassVar[float] = 30
    setup_retry_max_delay: ClassVar[float] = 15 * 60
    setup_pre_roll: ClassVar[float] = 15 * 60
    provider_timeout: ClassVar[float] = 30

    def __init__(self,game: Game):
        self.game = game
        self.on_finished: Callable[[], None] | None = None
        self.initialize_vars()

    def initialize_vars(self):
        self._stream_page_url = None
        self._page = None
        self._playlist_request = None
        self._stream_repackager = None
        self._playwright = None
        self._browser = None
        self._context = None
        self._setup_thread = None
        self._setup_lock = threading.Lock()
        self._provider_urls: list[str] | None = None
        self._last_good_provider: str | None = None
        self._demoted_providers: list[str] = []
        self._unstable_reacquisitions = 0
        self._setup_retry_delay = self.setup_retry_delay

    @property
    async def page(self) -> Page:
        if self._page is None:
            self._page = await self.instantiate_page()
        return self._page

    async def instantiate_page(self) -> Page:
        self._playwright, self._browser, self._context, page = await launch_browser_page()
        return page

    def start(self):
        if not self._is_setup_window_open():
            return
        with self._setup_lock:
            if self._stream_repackager is not None:
                return
            if self._setup_thread is not None and self._setup_thread.is_alive():
                return
            self._setup_thread = threading.Thread(target=self._run_setup, daemon=True)
            self._setup_thread.start()

    def _run_setup(self):
        while self._is_setup_window_open():
            try:
                asyncio.run(self._prepare_stream())
                self._setup_retry_delay = self.setup_retry_delay
                return
            except Exception as e:
                print(f"[{self.game.id}] stream setup failed: {e}")
                time.sleep(self._setup_retry_delay)
                self._increase_setup_retry_delay()

    def _increase_setup_retry_delay(self):
        self._setup_retry_delay = min(
            self._setup_retry_delay * 2, self.setup_retry_max_delay
        )

    async def _prepare_stream(self):
        try:
            await self.set_stream_repackager()
        finally:
            await self.exit_playwright_from_page()

    def _has_game_ended(self) -> bool:
        time_end = self._parse_game_end()
        if time_end is None:
            return False
        return datetime.now(timezone.utc) >= time_end

    def _is_setup_window_open(self) -> bool:
        """True while the game is close enough to be worth detecting a stream for.

        Streaming sites do not list games until shortly before tipoff, so
        retrying detection for far-future games only spins browsers. Detection
        starts once the pre-roll window opens; unparseable schedule times stay
        open so ad-hoc plugins (e.g. /development) keep working.
        """
        now = datetime.now(timezone.utc)
        time_end = self._parse_game_end()
        if time_end is not None and now >= time_end:
            return False
        time_start = self._parse_game_start()
        if time_start is not None and now < time_start - timedelta(
            seconds=self.setup_pre_roll
        ):
            return False
        return True

    def _parse_game_start(self) -> datetime | None:
        try:
            time_start = datetime.fromisoformat(self.game.time_start)
        except (TypeError, ValueError):
            return None
        if time_start.tzinfo is None:
            time_start = time_start.replace(tzinfo=timezone.utc)
        return time_start

    def _parse_game_end(self) -> datetime | None:
        try:
            time_end = datetime.fromisoformat(self.game.time_end)
        except (TypeError, ValueError):
            return None
        if time_end.tzinfo is None:
            time_end = time_end.replace(tzinfo=timezone.utc)
        return time_end

    def get_repackager(self) -> Stream_repackager_ffmpeg | None:
        return self._stream_repackager

    async def resolve_provider_urls(self) -> list[str]:
        """Candidate pages to try, in order. Default: the single stream page."""
        url = self.stream_page_url
        if not isinstance(url, str):
            url = await url
        return [url]

    def _order_provider_urls(self, urls: list[str]) -> list[str]:
        ordered = []
        last_good = self._last_good_provider
        if last_good in urls and last_good not in self._demoted_providers:
            ordered.append(last_good)
        for url in urls:
            if url not in ordered and url not in self._demoted_providers:
                ordered.append(url)
        for url in urls:
            if url in self._demoted_providers and url not in ordered:
                ordered.append(url)
        return ordered

    def note_playback_stable(self):
        """Called by the repackager after a long stable run; clears provider demotions."""
        self._demoted_providers = []
        self._unstable_reacquisitions = 0

    def _demote_last_good_provider(self):
        """The previous re-detect never led to a stable stream; its provider is suspect."""
        if self._last_good_provider is None:
            return
        if self._last_good_provider in self._demoted_providers:
            return
        self._demoted_providers.append(self._last_good_provider)
        print(
            f"[{self.game.id}] demoting provider {self._last_good_provider}: "
            f"re-detect did not lead to a stable stream"
        )

    def _reacquire_playlist_request(self) -> Playlist_request:
        self._unstable_reacquisitions += 1
        if self._unstable_reacquisitions > 1:
            self._demote_last_good_provider()
        provider_urls = self._provider_urls
        if provider_urls is None and self._stream_page_url is not None:
            provider_urls = [self._stream_page_url]
        if not provider_urls:
            raise Stream_not_found(f"stream page url not resolved for {self.game.id}")
        for url in self._order_provider_urls(provider_urls):
            if self._has_game_ended():
                raise Stream_not_found(f"game ended before stream found for {self.game.id}")
            try:
                playlist_request = detect_stream_sync(
                    url,
                    timeout=self.provider_timeout,
                )
            except Exception as e:
                print(f"[{self.game.id}] provider {url} failed: {e}")
                continue
            self._last_good_provider = url
            print(f"[{self.game.id}] stream re-detected via provider {url}")
            return playlist_request
        raise Stream_not_found(
            f"all {len(provider_urls)} providers failed for {self.game.id}"
        )

    def _notify_finished(self):
        if self.on_finished is None:
            return
        try:
            self.on_finished()
        except Exception as e:
            print(f"[{self.game.id}] on_finished callback failed: {e}")

    async def set_stream_repackager(self) -> Stream_repackager_ffmpeg:
        playlist_request = await self.get_playlist_request()
        self._stream_repackager = Stream_repackager_ffmpeg(
            self.game.id,
            playlist_request,
            reacquire_request=self._reacquire_playlist_request,
            stop_after=self._parse_game_end(),
            on_finished=self._notify_finished,
            on_stable=self.note_playback_stable,
        )
        return self._stream_repackager

    async def get_playlist_request(self) -> Playlist_request:
        page = await self.page
        provider_urls = await self.resolve_provider_urls()
        if not provider_urls:
            raise Stream_not_found(f"no provider urls resolved for {self.game.id}")
        self._provider_urls = provider_urls
        for url in self._order_provider_urls(provider_urls):
            if self._has_game_ended():
                raise Stream_not_found(f"game ended before stream found for {self.game.id}")
            try:
                detector = Stream_detector(
                    page,
                    url,
                    timeout=self.provider_timeout,
                )
                playlist_request = await detector.detect()
            except Exception as e:
                print(f"[{self.game.id}] provider {url} failed: {e}")
                continue
            self._last_good_provider = url
            print(f"[{self.game.id}] stream detected via provider {url}")
            self._playlist_request = playlist_request
            return playlist_request
        raise Stream_not_found(
            f"all {len(provider_urls)} providers failed for {self.game.id}"
        )

    async def get_playlist_local(self) -> str:
        self.start()
        repackager = self.get_repackager()
        if repackager is None:
            return Stream_repackager.build_unavailable_playlist()
        return repackager.playlist

    async def exit_playwright_from_page(self):
        if self._context is not None:
            await self._context.close()
        if self._browser is not None:
            await self._browser.close()
        if self._playwright is not None:
            await self._playwright.stop()
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None


class Crackstreams_mx(Site_plugin):
    domain_suffix = "mx"
    game_page_url_prefix: ClassVar[str] = f"https://crackstreams.{domain_suffix}"
    base_urls: ClassVar[dict[str,str]] = {
        "development": f"https://crackstreams.{domain_suffix}/league/nflstreams",
        "basketball": f"https://crackstreams.{domain_suffix}/league/nbastreams",
        "football": f"https://crackstreams.{domain_suffix}/league/nflstreams",
    }
     
    @property 
    def base_url(self) -> str:
        sport = self.game.sport
        return self.base_urls[sport]

    @property
    async def stream_page_url(self) -> str:
        if self._stream_page_url is None:
            await self.set_stream_page_url()
        return self._stream_page_url

    async def set_stream_page_url(self) -> str:
        page = await self.page
        await page.goto(self.base_url)
        game_elem =  self.get_game_card_elem(page)
        game_page_url_suffix = await game_elem.get_attribute("href")
        game_page_url = self.game_page_url_prefix + game_page_url_suffix
        print(game_page_url)
        self._stream_page_url = game_page_url

    def get_game_card_elem(self,page):
        elem = page.locator("a.card").filter(has_text=self.game.team_1).filter(has_text=self.game.team_2).first
        return elem

class Crackstreams_st(Site_plugin):
    domain_suffix = "st"
    game_page_url_prefix: ClassVar[str] = f"https://crackstreams.{domain_suffix}"
    base_urls: ClassVar[dict[str,str]] = {
        "development": f"https://crackstreams.{domain_suffix}/NFL",
        "basketball": f"https://crackstreams.{domain_suffix}/NBA",
        "football": f"https://crackstreams.{domain_suffix}/NFL",
    }
     
    @property 
    def base_url(self) -> str:
        sport = self.game.sport
        return self.base_urls[sport]

    @property
    async def stream_page_url(self) -> str:
        if self._stream_page_url is None:
            await self.set_stream_page_url()
        return self._stream_page_url

    async def set_stream_page_url(self) -> str:
        page = await self.page
        await page.goto(self.base_url)
        game_elem =  self.get_game_card_elem(page)
        game_stream_list_url_suffix = await game_elem.get_attribute("href")
        game_stream_list_url = self.game_page_url_prefix + game_stream_list_url_suffix
        print(game_stream_list_url)
        await page.goto(game_stream_list_url)
        game_stream_elem = self.get_game_card_elem(page)
        game_page_url= await game_stream_elem.get_attribute("href")
        print(game_page_url)
        self._stream_page_url = game_page_url

    def get_game_card_elem(self,page):
        elem = page.locator(f"a[href*='{self.game.team_1}']").first
        return elem


class Crackstreams_gy(Site_plugin):
    domain_suffix = "gy"
    game_page_url_prefix: ClassVar[str] = f"https://crackstreams.{domain_suffix}"
    provider_timeout: ClassVar[float] = 20
    base_urls: ClassVar[dict[str,str]] = {
        "development": f"https://crackstreams.{domain_suffix}/league/nflstreams",
        "basketball": f"https://crackstreams.{domain_suffix}/league/nbastreams",
        "football": f"https://crackstreams.{domain_suffix}/league/nflstreams",
    }

    @property 
    def base_url(self) -> str:
        sport = self.game.sport
        return self.base_urls[sport]

    async def resolve_provider_urls(self) -> list[str]:
        stream_page_url = await self.stream_page_url
        page = await self.page
        await page.goto(stream_page_url)
        embed_urls = extract_embed_urls(await page.content())
        if not embed_urls:
            return [stream_page_url]
        return [urljoin(stream_page_url, url) for url in embed_urls]

    @property
    async def stream_page_url(self) -> str:
        if self._stream_page_url is None:
            await self.set_stream_page_url()
        return self._stream_page_url

    async def set_stream_page_url(self) -> str:
        page = await self.page
        await page.goto(self.base_url)
        game_elem =  self.get_game_card_elem(page)
        game_page_url_suffix = await game_elem.get_attribute("href")
        game_page_url = urljoin(page.url, game_page_url_suffix)
        print(game_page_url)
        self._stream_page_url = game_page_url

    def get_game_card_elem(self,page):
        elem = (
            page.locator("a.card, a[href*='/event/'], a[href*='/stream/']")
            .filter(has_text=self.game.team_1)
            .filter(has_text=self.game.team_2)
            .first
        )
        return elem



class Development(Site_plugin):
    def __init__(self,stream_page_url: str):
        self.stream_page_url = stream_page_url
        super().__init__(game=Game(
            "development",
            "development",
            "team_dev_1",
            "team_dev_2",
            "now",
            "later",
            "development"
        ))


class Sportsurge(Site_plugin):
    base_url: ClassVar[dict[str,str]] = {
        "development": "https://soccersurge.io/#",
        "soccer": "https://soccersurge.io/",
        "basketball": "https://v2.sportsurge.net/watch-basketball-streams/",
        "baseball": "https://v2.sportsurge.net/watch-baseball-streams/",
        "NFL": "https://v2.sportsurge.net/watch-nfl-streams/",
    }
     
    preferred_sites: ClassVar[dict[str,list[str]]] = {
        "soccer": ["tvsportslive","iframely","socowatch"],
        "NFL": ["tvsportslive","streameast"]
    }

    def __init__(self):
        self.set_team_data()
    
    def set_team_data(self):
        team_data_path = Path(__file__).resolve().parent / "data/team_data.json"
        with open(team_data_path,"r") as f:
            self.team_data = json.load(f)

    def get_base_url(self,team_name: str) -> str:
        team_data = self.team_data[team_name]
        if team_data["sport"] in self.base_url:
            base_url = self.base_url[team_data["sport"]]
        elif team_data["league"] in self.base_url:
            base_url = self.base_url[team_data["league"]]
        else:
            raise ValueError(f"[ERROR] Team {team_name}'s sport ({team_data["sport"]}) and league ({team_data["league"]}) not configured in plugin")
        return base_url

    def get_current_game_url(self,team_name: str,provider: str = None,retries: int = 10) -> str:
        print("LOG: getting current game url (Sportsuge.get_current_game_url()")
        with sync_playwright() as p:
            browser = p.chromium.launch(
                channel="chrome",
                headless=False,
                env=resolve_browser_env(),
                args=["--ozone-platform=x11"],
            )
            try:
                context = browser.new_context(no_viewport=True)
                page = context.new_page()
                base_url = self.get_base_url(team_name=team_name)
                print(base_url)
                page.goto(base_url, wait_until="domcontentloaded")
                try:
                    page.wait_for_function(
                        "() => !document.title.includes('Just a moment')",
                        timeout=20000,
                    )
                except Exception:
                    page.screenshot(path="challenge_stuck.png")
                    raise RuntimeError("Challenge did not clear on its own (likely interactive)")
                page.screenshot(path="debug_error.png")
                with open("page_content.html","w") as f:
                    f.write(page.content())

                # 2. Safely normalize team_name to lowercase for URL matching
                clean_team_name = team_name.lower().strip()

                # 3. Explicitly wait for the match card to exist before attempting to click
                target_match = page.locator(f"a.match-row[href*='{clean_team_name}']").first
                target_match.wait_for(state="visible", timeout=10000)
                with page.expect_navigation(wait_until="domcontentloaded", timeout=10000):
                    target_match.click()
                streaming_site_elems_search = page.locator("div.stream-item").filter(has_text=provider)
                if streaming_site_elems_search.count() > 0:
                    game_url = streaming_site_elems_search.first.get_attribute("data-href")
                else:
                    raise ValueError("could not find streaming site")
                return game_url
            finally:
                browser.close()



    def get_current_game_url_all(self,team_name: str,provider: str = None,retries: int = 10) -> str:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=False,  # Must be False so the player initializes
                env=resolve_browser_env(),
                args=[
                    "--ozone-platform=x11",
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox"
                ]
            )
            try:
                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    viewport={"width": 3840, "height": 2160}
                )

                page = browser.new_page()

                page.goto(self.get_base_url(team_name=team_name))

                with page.expect_navigation(wait_until="domcontentloaded",timeout=10000):
                    page.locator("a").filter(has_text=team_name).first.click(timeout=10000)

                streaming_site_elems_search = page.locator("div.stream-item").filter(has_text=provider)
                if streaming_site_elems_search.count() > 0:
                    game_url = [elem.get_attribute("data-href") for elem in streaming_site_elems_search.all()]
                else:
                    raise ValueError("could not find streaming site")
                return game_url
            finally:
                browser.close()

class Streameast(Site_plugin):
    game_page_url_prefix: ClassVar[str] = "https://v2.streameast.ga"
    base_url: ClassVar[dict[str,str]] = {
        "development": "https://soccersurge.io/#",
        "soccer": "https://v2.streameast.ga/soccer-streams",
        "basketball": "https://v2.streameast.ga/nba-streams",
        "baseball": "https://v2.streameast.ga/mlb-streams",
        "NFL": "https://v2.streameast.ga/nfl-streams",
    }
     
    def __init__(self):
        self.set_team_data()    

    def set_team_data(self):
        team_data_path = Path(__file__).resolve().parent / "data/team_data.json"
        with open(team_data_path,"r") as f:
            self.team_data = json.load(f)

    def get_base_url(self,team_name: str) -> str:
        team_data = self.team_data[team_name]
        if team_data["sport"] in self.base_url:
            base_url = self.base_url[team_data["sport"]]
        elif team_data["league"] in self.base_url:
            base_url = self.base_url[team_data["league"]]
        else:
            raise ValueError(f"[ERROR] Team {team_name}'s sport ({team_data["sport"]}) and league ({team_data["league"]}) not configured in plugin")
        return base_url

    def get_current_game_url(self,team_name: str,provider: str = None,retries: int = 10) -> str:
        print("LOG: getting current game url (Streameast.get_current_game_url()")
        with sync_playwright() as p:
            browser = p.chromium.launch(
                channel="chrome",
                headless=False,
                env=resolve_browser_env(),
                args=["--ozone-platform=x11"],
            )
            try:
                context = browser.new_context(no_viewport=True)
                page = context.new_page()
                base_url = self.get_base_url(team_name=team_name)
                print(base_url)
                page.goto(base_url)
                #page.screenshot("base_url.out")
                try:
                    page.wait_for_function(
                        "() => !document.title.includes('Just a moment')",
                        timeout=20000,
                    )
                except Exception:
                    page.screenshot(path="challenge_stuck.png")
                    raise RuntimeError("Challenge did not clear on its own (likely interactive)")

                game_page_elem = page.locator(f'a.m-card__link[href*="{team_name}" i]').first

                if not game_page_elem is None:
                    game_url_relative = game_page_elem.get_attribute("href")
                    game_url = f"{self.game_page_url_prefix}{game_url_relative}"
                    print(f"Found game url: {game_url}")
                else:
                    raise ValueError("could not find streaming site")
                return game_url
            finally:
                browser.close()










