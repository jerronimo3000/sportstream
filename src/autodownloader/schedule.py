from dataclasses import dataclass
import icalendar as ical
from icalendar import Calendar, Component
from functools import cached_property
from pathlib import Path
from typing import ClassVar
import calendar
import json
from datetime import datetime,timezone,timedelta
import pytz
import xmltv
import xml.etree.ElementTree as ET
from xml.dom import minidom
import copy
import requests

from autodownloader.constants import REDZONE_TEAM

REDZONE_CHANNEL = "redzone"
REDZONE_DISPLAY_NAME = "NFL Redzone"
EASTERN_TIMEZONE = pytz.timezone("America/New_York")

class Schedule_generator_from_calendar:
    def generate_schedule_from_calendar(self):
        schedule = Schedule()
        schedule.add_games(self.get_games_from_calendar())
        return {self.sport: schedule.schedule}

    def get_games_from_calendar(self):
        return [
            self.create_game_from_calendar_event(component)
            for component in self.calendar.walk()
            if is_event(component)
        ]

    @cached_property
    def sport_data(self):
        with open(Path(__file__).resolve().parent / "data/sport_data.json") as f:
            data = json.load(f)
        return data

    def get_time_start_from_component(self,component: Component) -> datetime:
        dt = component.get("dtstart").dt
        dt_utc = self.enforce_utc_timezone_info(dt)
        time_start_ical = dt_utc.isoformat()
        return time_start_ical
    def get_time_end_from_component(self,component: Component) -> datetime:
        dt = component.get("dtend").dt
        dt_utc = self.enforce_utc_timezone_info(dt)
        time_end_ical = dt_utc.isoformat()
        return time_end_ical
    
    def enforce_utc_timezone_info(self,dt: datetime) -> datetime:
        if dt.tzinfo is None:
            dt_utc = dt.replace(tzinfo=timezone.utc)
        else:
            dt_utc = dt.astimezone(timezone.utc)

        return dt_utc

    def get_sport_id(self) -> str:
        return self.sport_data["sports"][self.sport]["sport_id"]
    def get_league_id(self) -> str:
        return self.sport_data["sports"][self.sport]["leagues"][self.league]["league_id"]
    def get_team_index(self,team_1: str) -> str:
        try:
            team_index = self.sport_data["sports"][self.sport]["leagues"][self.league]["teams"].index(team_1)
        except ValueError:
            team_index = 1000
        return team_index

    def construct_game_id(self,team_1: str, game_time_start: str) -> str:
        time = datetime.fromisoformat(game_time_start)
        time_str = time.strftime(r"%y%m%d%H%M")
        return f"{self.get_sport_id()}{self.get_league_id()}{self.get_team_index(team_1)}{time_str}"

    def create_game_from_calendar_event(self,component: Component) -> dict:
        game = {}
        teams = self.get_teams_from_calendar_string(component["SUMMARY"])
        game["team_1"] = teams[0]
        game["team_2"] = teams[1]
        game["time_start"] = self.get_time_start_from_component(component)
        game["time_end"] = self.get_time_end_from_component(component)
        game["id"] = self.construct_game_id(game["team_1"],game["time_start"])
        return game


class Schedule_generator_from_calendar_MLB(Schedule_generator_from_calendar):
    sport: ClassVar[str] = "baseball"
    league: ClassVar[str] = "MLB"
    
    def __init__(self,calendar_file: Path | str = Path(__file__).resolve().parent / "data/MLB_cal.ics"):
        self.calendar_file = calendar_file

    @cached_property
    def calendar(self):
        with open(self.calendar_file,"rb") as cal:
            return Calendar.from_ical(cal.read())

    def get_teams_from_calendar_string(self,summary: str) -> list[str]:
        teams = summary.split(" @ ")
        standardized_teams = [self.get_standardized_team(team) for team in teams]
        # if not all(team is None for team in standardized_teams):
        #     print(standardized_teams)
        return standardized_teams

    def get_standardized_team(self,team: str) -> str:
        all_teams = self.sport_data["sports"][self.sport]["leagues"][self.league]["teams"]
        for standard_team in all_teams:
            if standard_team in team.lower():
                return standard_team

class Schedule_generator_from_calendar_NFL(Schedule_generator_from_calendar):
    sport: ClassVar[str] = "football"
    league: ClassVar[str] = "NFL"
    
    def __init__(self,calendar_file: Path | str = Path(__file__).resolve().parent / "data/NFL_cal.ics"):
        self.calendar_file = calendar_file

    @cached_property
    def calendar(self):
        with open(self.calendar_file,"rb") as cal:
            return Calendar.from_ical(cal.read())

    def get_time_end_from_component(self,component=Component) -> datetime:
        time_start = datetime.fromisoformat(self.get_time_start_from_component(component=component))
        time_end = time_start + timedelta(hours=5)
        return datetime.isoformat(time_end)

    def get_teams_from_calendar_string(self,summary: str) -> list[str]:
        teams = summary.split(" @ ")
        standardized_teams = [self.get_standardized_team(team) for team in teams]
        # if not all(team is None for team in standardized_teams):
        #     print(standardized_teams)
        return standardized_teams

    def get_standardized_team(self,team: str) -> str:
        all_teams = self.sport_data["sports"][self.sport]["leagues"][self.league]["teams"]
        for standard_team in all_teams:
            if standard_team in team.lower():
                return standard_team


class Schedule_generator_from_calendar_NBA(Schedule_generator_from_calendar):
    sport: ClassVar[str] = "basketball"
    league: ClassVar[str] = "NBA"
    
    def __init__(self,calendar_file: Path | str = Path(__file__).resolve().parent / "data/NBA_cal.ics"):
        self.calendar_file = calendar_file

    @cached_property
    def calendar(self):
        with open(self.calendar_file,"rb") as cal:
            return Calendar.from_ical(cal.read())

    def get_teams_from_calendar_string(self,summary: str) -> list[str]:
        teams = summary.split(" @ ")
        standardized_teams = [self.get_standardized_team(team) for team in teams]
        # if not all(team is None for team in standardized_teams):
        #     print(standardized_teams)
        return standardized_teams

    def get_standardized_team(self,team: str) -> str:
        all_teams = self.sport_data["sports"][self.sport]["leagues"][self.league]["teams"]
        for standard_team in all_teams:
            if standard_team in team.lower():
                return standard_team
    def get_time_end_from_component(self,component=Component) -> datetime:
        time_start = datetime.fromisoformat(self.get_time_start_from_component(component=component))
        time_end = time_start + timedelta(hours=4)
        return datetime.isoformat(time_end)

class Redzone_schedule_creator:
    """Condenses each Sunday's slate of games into a single redzone entry.

    Redzone is a whip-around broadcast, not a matchup: the entry spans the
    whole day's games, from the earliest game's start to the latest game's
    end, using the times already on the schedule. The entry carries the
    redzone broadcast name as both teams so it flows through schedule
    lookups and stream-card matching like any other game.
    """

    def __init__(self, id_creator: Schedule_generator_from_calendar):
        self.id_creator = id_creator

    def create_redzone_channel(self, games: list[dict]) -> dict:
        return {
            "games": [
                self.create_redzone_game(sunday_games)
                for sunday_games in self.group_games_by_sunday(games)
            ]
        }

    def group_games_by_sunday(self, games: list[dict]) -> list[list[dict]]:
        """Groups games by the Sunday they kick off on, US Eastern time;
        games on any other day are ignored."""
        games_by_sunday: dict = {}
        for game in games:
            start = self.get_game_start_in_eastern(game)
            if start.weekday() != calendar.SUNDAY:
                continue
            games_by_sunday.setdefault(start.date(), []).append(game)
        return [games_by_sunday[day] for day in sorted(games_by_sunday)]

    def get_game_start_in_eastern(self, game: dict) -> datetime:
        return datetime.fromisoformat(game["time_start"]).astimezone(EASTERN_TIMEZONE)

    def create_redzone_game(self, sunday_games: list[dict]) -> dict:
        time_starts = [datetime.fromisoformat(game["time_start"]) for game in sunday_games]
        time_ends = [datetime.fromisoformat(game["time_end"]) for game in sunday_games]
        time_start = min(time_starts)
        time_end = max(time_ends)
        return {
            "team_1": REDZONE_TEAM,
            "team_2": REDZONE_TEAM,
            "time_start": time_start.isoformat(),
            "time_end": time_end.isoformat(),
            "id": self.id_creator.construct_game_id(REDZONE_TEAM, time_start.isoformat()),
        }

class Schedule:
    def __init__(self):
        self.schedule = {"channels": {1: {"games": []}}}

    def add_games(self, games: list[dict]):
        """Place every game on the lowest channel it fits.

        Games are processed in chronological order no matter what order they
        arrive in, so the earliest game of the day always claims channel 1.
        """
        for game in sorted(games, key=lambda game: game["time_start"]):
            self.add_game(game)

    def add_game(self,game: dict):
        open_channel = self.get_first_open_channel(game)
        self._add_game_to_channel(game,open_channel)

    def get_first_open_channel(self,game: dict) -> int:
        numbered_channels = self.get_numbered_channels()
        for channel in numbered_channels:
            if not self._interferes_with_existing_game_on_channel(game,channel):
                return channel
        return max(numbered_channels) + 1

    def get_numbered_channels(self) -> list[int]:
        """Channels games can be packed onto; named channels like the
        redzone channel hold their own entries."""
        return sorted(
            int(channel)
            for channel in self.schedule["channels"]
            if str(channel).isdigit()
        )

    def _interferes_with_existing_game_on_channel(self,game: dict, channel: int) -> bool:
        existing_games = self.schedule["channels"][channel]["games"]
        return any(self._windows_conflict(game, existing_game) for existing_game in existing_games)

    def _windows_conflict(self, game: dict, existing_game: dict) -> bool:
        """True when the two game windows share at least one instant.

        Windows that only touch — one ends exactly when the other begins —
        conflict too: at any instant a channel's live-game lookup ranks the
        game that just ended and the game that just started identically, so
        back-to-back games need separate channels to stay tellable apart.
        """
        game_start = datetime.fromisoformat(game["time_start"])
        game_end = datetime.fromisoformat(game["time_end"])
        existing_start = datetime.fromisoformat(existing_game["time_start"])
        existing_end = datetime.fromisoformat(existing_game["time_end"])
        return game_start <= existing_end and existing_start <= game_end
    
    def _add_game_to_channel(self,game: dict, channel: id):
        if channel in self.schedule["channels"]:
            self.schedule["channels"][channel]["games"].append(game)
        else:
            self.schedule["channels"][channel] = {"games": [game]}


class Epg_xml_generator:
    def __init__(self,schedule: dict, data_directory: Path | None = None):
        self.schedule = schedule
        self.data_directory = data_directory if data_directory is not None else Path(__file__).resolve().parent / "data"
        self.tv: ET.Element | None = None
        
    
    def generate_epg_xml(self):
        self.initialize_base_element()
        self.write_channels()
        self.write_programs()
        self.write_to_disk()

    def initialize_base_element(self):
        self.tv = ET.Element(
            "tv",
            {
                "generator-info-name": "The Ocean",
                "generator-info-url": "A boat on the Ocean"
            }
        )

    def write_channels(self):
        for sport in self.schedule:
            self.write_all_channels_for_sport(sport)

    def write_all_channels_for_sport(self,sport: str):
        for channel in self.schedule[sport]["channels"]:
            self.write_single_channel(sport,channel)

    def write_single_channel(self,sport: str,channel: str):
        channel_element = ET.SubElement(self.tv,"channel",id=f"{sport}_{channel}")
        display_name = ET.SubElement(channel_element,"display-name")
        display_name.text = get_epg_display_name(sport,channel)
    
    def write_to_disk(self):
        raw_xml_bytes = ET.tostring(self.tv, encoding="utf-8")
        reparsed = minidom.parseString(raw_xml_bytes)
        pretty_xml = reparsed.toprettyxml(indent="    ")
        with open(self.data_directory / "epg.xml","w") as f:
            f.write(pretty_xml)

    def write_programs(self):
        for sport in self.schedule:
            for channel in self.schedule[sport]["channels"]:
                for game in self.schedule[sport]["channels"][channel]["games"]:
                    full_game_info = copy.copy(game)
                    full_game_info["sport"] = sport
                    full_game_info["channel"] = channel
                    self.write_single_program(full_game_info)
    
    def write_single_program(self,game_info: dict):
        program = ET.SubElement(
            self.tv,
            "programme",
            start=datetime.fromisoformat(game_info["time_start"]).strftime("%Y%m%d%H%M%S %z"),
            stop=datetime.fromisoformat(game_info["time_end"]).strftime("%Y%m%d%H%M%S %z"),
            channel=f"{game_info["sport"]}_{game_info["channel"]}"
        )

        title = ET.SubElement(program, "title", lang="en")
        title.text = get_program_title(game_info)


def get_epg_display_name(sport: str, channel: str) -> str:
    """The channel name shown in the guide; the redzone channel is named
    for the broadcast it carries."""
    if str(channel) == REDZONE_CHANNEL:
        return REDZONE_DISPLAY_NAME
    return f"{sport} {channel}"


def get_program_title(game_info: dict) -> str:
    """A redzone entry lists the broadcast name, not a team playing itself."""
    if game_info["team_1"] == game_info["team_2"]:
        return game_info["team_1"]
    return f"{game_info["team_1"]} @ {game_info["team_2"]}"


def is_event(cal_component: Component) -> bool:
    return cal_component.name == "VEVENT" and " @ " in cal_component.get("SUMMARY")


class M3U_generator:
    def __init__(self,schedule: dict, host_ip_and_port: str, data_directory: Path | None = None):
        self.schedule = schedule
        self.host_ip_and_port = host_ip_and_port
        self.data_directory = data_directory if data_directory is not None else Path(__file__).resolve().parent / "data"
        self.output_format = None
    
    @property
    def m3u_string(self):
        m3u_string_list = ["#EXTM3U"]
        guide_channel = 1
        for sport in self.schedule:
            for channel in self.schedule[sport]["channels"]:
                channel_string_creator = M3u_channel_string_creator(
                    sport=sport,
                    global_channel=guide_channel,
                    sport_channel=channel,
                    host_ip_and_port=self.host_ip_and_port,
                    output_format = self.output_format
                )
                m3u_string_list.extend(channel_string_creator.get_channel_string())
                guide_channel += 1
        
        final_m3u_string = "\n".join(m3u_string_list)
        return final_m3u_string

    def Write_m3u(self,filename: str | None = None,output_format: str | None = None):
        self.output_format = output_format
        if filename is None:
            filename = "channels.m3u"
    
        with open(self.data_directory / filename, "w") as f:
            f.write(self.m3u_string)
                
@dataclass
class M3u_channel_string_creator:
    sport: str
    global_channel: int
    sport_channel: int | str
    host_ip_and_port: str
    output_format: str | None = None

    @property
    def m3u_line_2(self):
        line = {
            None: f"http://{self.host_ip_and_port}/{self.sport}/{self.sport_channel}",
            "tv_head_end": f"pipe:///usr/local/bin/tvhe_pipe_command.sh http://{self.host_ip_and_port}/{self.sport}/{self.sport_channel} {self.sport}_{self.sport_channel}"
        }
        return line[self.output_format]

    @property
    def tvg_name(self) -> str:
        # the redzone channel shows the broadcast's name; every other
        # channel's display name is zero-padded so single-digit channels
        # sort correctly, while tvg-id and the pipe url stay unpadded so
        # epg.xml matching and tvheadend's mux matching keep working
        if str(self.sport_channel) == REDZONE_CHANNEL:
            return REDZONE_DISPLAY_NAME
        zero_padded_channel_number = str(self.sport_channel).zfill(2)
        return f"{self.sport}_{zero_padded_channel_number}"

    def get_channel_string(self):
        tvg_id = f"{self.sport}_{self.sport_channel}"
        tvg_name = self.tvg_name
        group_title = "Sports"
        
        m3u_line_1 = rf'#EXTINF:-1 tvg-id="{tvg_id}" tvg-name="{tvg_name}" group_title="{group_title}" channel-id="{self.global_channel}", {tvg_name}'
        m3u_line_2 = self.m3u_line_2

        full_m3u_string = [m3u_line_1,m3u_line_2]
        return full_m3u_string

class Calendar_source_downloader:
    def __init__(self,sources_file: Path | str = Path(__file__).resolve().parent / "data/calendar_sources.json"):
        self.sources_file = sources_file

    @cached_property
    def calendar_sources(self):
        with open(self.sources_file) as f:
            return json.load(f)

    def download_all_calendars(self):
        for league,url in self.calendar_sources.items():
            self.download_calendar(league,url)

    def download_calendar(self,league: str,url: str):
        try:
            response = requests.get(url,timeout=30)
            response.raise_for_status()
        except requests.RequestException as error:
            print(f"Failed to download {league} calendar: {error}")
            return

        destination = self.get_calendar_file_path(league)
        with open(destination,"wb") as f:
            f.write(response.content)
        print(f"Downloaded {league} calendar to {destination.name}")

    def get_calendar_file_path(self,league: str) -> Path:
        return Path(__file__).resolve().parent / "data" / f"{league}_cal.ics"

def stringify_channel_keys(schedule: dict) -> dict:
    """Channel numbers as strings, the shape schedule.json has on disk and
    the shape consumers index channels with."""
    return json.loads(json.dumps(schedule))

def download_calendars():
    Calendar_source_downloader().download_all_calendars()

def build_schedule() -> dict:
    """Rebuild the schedule from the calendar files currently on disk.

    The MLB schedule is generated like the others but kept out of the live
    schedule, as before: only NBA and NFL games are served. The football
    schedule also carries a redzone channel: one whip-around entry per
    Sunday of games.
    """
    schedule_NBA = Schedule_generator_from_calendar_NBA().generate_schedule_from_calendar()
    schedule_MLB = Schedule_generator_from_calendar_MLB().generate_schedule_from_calendar()
    schedule_NFL = Schedule_generator_from_calendar_NFL().generate_schedule_from_calendar()
    schedule_NFL["football"]["channels"][REDZONE_CHANNEL] = create_redzone_channel(
        schedule_NFL["football"]
    )
    return stringify_channel_keys(schedule_NBA | schedule_NFL)


def create_redzone_channel(football_schedule: dict) -> dict:
    """The redzone channel: the whole football slate condensed into one
    entry per Sunday."""
    games = [
        game
        for channel in football_schedule["channels"].values()
        for game in channel["games"]
    ]
    creator = Redzone_schedule_creator(Schedule_generator_from_calendar_NFL())
    return creator.create_redzone_channel(games)

def write_schedule_json(schedule: dict, data_directory: Path):
    """Write schedule.json atomically, so a crash mid-write cannot corrupt
    the file the server loads at startup."""
    destination = data_directory / "schedule.json"
    temporary_destination = data_directory / "schedule.json.tmp"
    with open(temporary_destination, "w") as f:
        json.dump(schedule, f, indent=4)
    temporary_destination.replace(destination)

def write_schedule_files(schedule: dict, data_dir: Path | None = None):
    """Write every on-disk artifact derived from a schedule: schedule.json,
    both channel m3u lists, and epg.xml."""
    if data_dir is None:
        data_dir = Path(__file__).resolve().parent / "data"

    write_schedule_json(schedule, data_dir)
    m3u_creator = M3U_generator(schedule=schedule, host_ip_and_port="192.168.50.109:8900", data_directory=data_dir)
    m3u_creator.Write_m3u()
    m3u_creator.Write_m3u(filename="channels_tv_head_end.m3u", output_format="tv_head_end")
    epg_creator = Epg_xml_generator(schedule, data_directory=data_dir)
    epg_creator.generate_epg_xml()

if __name__ == "__main__":
    download_calendars()
    write_schedule_files(build_schedule())