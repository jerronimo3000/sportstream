from playwright.async_api import async_playwright,Page,Browser,Request
from dataclasses import dataclass
from abc import ABC, abstractmethod
from typing import ClassVar
import json
from pathlib import Path
from .game_data import Game
from functools import cached_property
import shutil
import subprocess
import re
from flask import Response
import time
import sys
import threading





@dataclass
class Playlist_request:
    url: str
    cookies_header: str
    all_headers: str


def clean_headers(headers: dict[str,str]) -> str:
    clean_headers = {
        k: v for k, v in headers.items()
        if not k.startswith(":") and k not in ("host", "content-length")
    }
    return clean_headers

def build_headers_str(headers: dict[str,str]) -> str:
    return "".join(f"{k}: {v}\r\n" for k,v in headers.items())

async def get_playlist_request(page: Page, raw_request: Request) -> Playlist_request:
    url = raw_request.url
    headers_raw = await raw_request.all_headers()
    headers_raw["accept-encoding"] = "identity"
    headers = clean_headers(headers_raw)
    cookies = await page.context.cookies()
    cookie_str = "; ".join([f"{c['name']}={c['value']}" for c in cookies])

    print(f"FOUND PLAYLIST URL: {raw_request.url}")
    return Playlist_request(
        url=url,
        cookies_header=cookie_str,
        all_headers=headers
    )

async def intercept_playlist_request(page,url: str,match_string: str) -> Request:
    print("Intercepting playlist request...")
    match_string = "apple.mpegurl"
    async with page.expect_response(lambda r: match_string in r.headers.get("content-type","").lower(),timeout=30000) as response_info:
        await page.goto(url)
    response_val = await response_info.value
    #print(await response_val.body())
    time.sleep(5)
    return response_val.request

def read_file_chunks(path):
    with open(path, "rb") as f:
        while chunk := f.read(188*100):
            yield chunk

class Stream_repackager(ABC):
    segment_parent_dir: ClassVar[Path] = Path("/dev/shm/sportstream")
    host_address: ClassVar[str] = "http://192.168.50.109:8900"

    @abstractmethod
    def playlist(self):
        pass

class Stream_repackager_ffmpeg(Stream_repackager):
    segment_parent_dir: ClassVar[Path] = Path("/dev/shm/sportstream")
    host_address: ClassVar[str] = "http://192.168.50.109:8900"

    def __init__(self,stream_id: str, playlist_request: Playlist_request):
        self.initialize_state_vars()
        self.stream_id = stream_id
        self.playlist_request = playlist_request
        self.set_output_dir()
        self.start()

    def initialize_state_vars(self):
        self.ffmpeg = None

    def set_output_dir(self):
        self.output_dir = self.segment_parent_dir / f"{self.stream_id}/"

    def start(self):
        self.remove_files()
        self.ffmpeg = self._start_ffmpeg()
    def stop(self):
        if self.ffmpeg is None:
            print(f"ffmpeg not started for stream id {self.stream_id}")
        else:
            self.ffmpeg.terminate()
            self.remove_files()

    def remove_files(self):
        shutil.rmtree(self.output_dir, ignore_errors=True)
    def _start_ffmpeg(self):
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
            "-i", self.playlist_request.url,
            "-c", "copy",
            "-f", "hls",
            "-hls_segment_type", "mpegts",
            "-hls_time", "6",
            "-hls_list_size", "10",
            "-hls_flags", "delete_segments+temp_file+omit_endlist",
            "-hls_segment_filename", str(self.output_dir / "seg_%08d.ts"),
            str(output_dir / "index.m3u8"),
        ]

        return subprocess.Popen(command)

    @property
    def playlist(self) -> str:
        playlist_ffmpeg = self.get_ffmpeg_playlist()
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
        with open(self.output_dir / "index.m3u8", "r") as f:
            playlist = f.readlines()
        return playlist

    def serve_segment(self,segment_id: str):
        filepath = self.output_dir / f"seg_{segment_id}.ts"
        return Response(
            read_file_chunks(filepath),
            headers={"Content-Type": "video/mp2t"}
        )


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
    def __init__(self,game: Game):
        self.game = game
        self.initialize_vars()

    def initialize_vars(self):
        self._stream_page_url = None
        self._page = None
        self._playlist_request = None
        self._stream_repackager = None

    @property
    async def page(self) -> Page:
        if self._page is None:
            self._page = await self.instantiate_page()
        return self._page

    async def instantiate_page(self) -> Page:
        self.p = await async_playwright().start()
        browser = await self.p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--autoplay-policy=no-user-gesture-required"
            ]
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080}
        )    
        return await context.new_page()
    
    async def set_stream_repackager(self) -> Stream_repackager_ffmpeg:
        playlist_request = await self.get_playlist_request()
        self._stream_repackager = Stream_repackager_ffmpeg(self.game.id,playlist_request)
        return self._stream_repackager

    async def get_playlist_request(self) -> Playlist_request:
        page = await self.page
        browser_playlist_request = await self._intercept_playlist_request()
        playlist_request = await get_playlist_request(page,browser_playlist_request)

        return playlist_request

    async def _intercept_playlist_request(self) -> Request:
        page = await self.page
        stream_page_url = await self.stream_page_url

        request = await intercept_playlist_request(page,stream_page_url,"application")
        return request 

    async def get_playlist_local(self) -> str:
        try:
            repackager = self._stream_repackager or await self.set_stream_repackager()
            return repackager.playlist
        finally:
            await self.exit_playwright_from_page()

    async def exit_playwright_from_page(self):
        page = await self.page
        context = page.context
        browser = context.browser
        await page.close()
        await context.close()
        await browser.close()
        await self.p.stop()
        self._page = None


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
        page = await self.instantiate_page()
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
        page = await self.instantiate_page()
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
            browser = p.chromium.launch(channel="chrome", headless=False)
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
                browser.close()
            return game_url



    def get_current_game_url_all(self,team_name: str,provider: str = None,retries: int = 10) -> str:
         with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=False,  # Must be False so the player initializes
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox"
                ]
            )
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
                browser.close()
            return game_url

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
            browser = p.chromium.launch(channel="chrome", headless=False)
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
                browser.close()
            return game_url










