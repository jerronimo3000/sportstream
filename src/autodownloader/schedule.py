from dataclasses import dataclass
import icalendar as ical
from icalendar import Calendar, Component
from abc import ABC, abstractmethod
from functools import cached_property
from pathlib import Path
from typing import ClassVar
import json
from datetime import datetime,timezone,timedelta
import pytz
import xmltv
import xml.etree.ElementTree as ET
from xml.dom import minidom
import copy
import requests

class Schedule_generator_from_calendar(ABC):
    @abstractmethod
    def generate_schedule_from_calendar(self):
        pass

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

    def generate_schedule_from_calendar(self):
        schedule = Schedule()
        for component in self.calendar.walk():
            if is_event(component):
                game = self.create_game_from_calendar_event(component)
                schedule.add_game(game)
        return {self.sport: schedule.schedule}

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


    def generate_schedule_from_calendar(self):
        schedule = Schedule()
        for component in self.calendar.walk():
            if is_event(component):
                game = self.create_game_from_calendar_event(component)
                schedule.add_game(game)
        return {self.sport: schedule.schedule}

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

    def generate_schedule_from_calendar(self):
        schedule = Schedule()
        for component in self.calendar.walk():
            if is_event(component):
                game = self.create_game_from_calendar_event(component)
                schedule.add_game(game)
        return {self.sport: schedule.schedule}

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
class Schedule:
    def __init__(self):
        self.schedule = {"channels": {1: {"games": []}}}

    def add_game(self,game: dict):
        open_channel = self.get_first_open_channel(game)
        self._add_game_to_channel(game,open_channel)

    def get_first_open_channel(self,game: dict) -> int:
        existing_free_channel = False
        for channel in self.schedule["channels"]:
            if not self._interferes_with_existing_game_on_channel(game,channel):
                existing_free_channel = channel
                break
        if existing_free_channel:
            open_channel = existing_free_channel
        else:
            open_channel = max(self.schedule["channels"]) + 1
        return open_channel

    def _interferes_with_existing_game_on_channel(self,game: dict, channel: int) -> bool:
        existing_games = self.schedule["channels"][channel]["games"]

        interferes = False
        for existing_game in existing_games:
            game_start_time = datetime.fromisoformat(game["time_start"])
            game_end_time = datetime.fromisoformat(game["time_end"])
            existing_game_start_time = datetime.fromisoformat(existing_game["time_start"])
            existing_game_end_time = datetime.fromisoformat(existing_game["time_end"])
            if (game_start_time >= existing_game_start_time) and (game_start_time <= existing_game_end_time):
                interferes = True
            if (game_end_time >= existing_game_start_time) and (game_end_time <= existing_game_end_time):
                interferes = True
            if (existing_game_start_time >= game_start_time) and (existing_game_end_time <= game_end_time):
                interferes = True
        
        return interferes
    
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
        channels_per_sport = {sport: self.get_max_number_of_channels(sport) for sport in self.schedule}
        for sport, num_channels in channels_per_sport.items():
            self.write_all_channels_for_sport(sport,num_channels)
    
    def get_max_number_of_channels(self,sport: str) -> int:
        channels_needed_per_day = [len(self.schedule[sport]["channels"]) for date in self.schedule[sport]]
        return max(channels_needed_per_day)
    
    def write_all_channels_for_sport(self,sport,num_channels):
        for i in range(1,num_channels+1):
            self.write_single_channel(sport,i)

    def write_single_channel(self,sport,channel_num):
        name = f"{sport}_{channel_num}"
        channel = ET.SubElement(self.tv, "channel",id=name)
        display_name = ET.SubElement(channel,"display-name")
        display_name.text = f"{sport} {channel_num}"
    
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
        title.text = f"{game_info["team_1"]} @ {game_info["team_2"]}"

        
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
    sport_channel: int
    host_ip_and_port: str
    output_format: str | None = None

    @property
    def m3u_line_2(self):
        line = {
            None: f"http://{self.host_ip_and_port}/{self.sport}/{self.sport_channel}",
            "tv_head_end": f"pipe:///usr/local/bin/tvhe_pipe_command.sh http://{self.host_ip_and_port}/{self.sport}/{self.sport_channel} {self.sport}_{self.sport_channel}"
        }
        return line[self.output_format]

    def get_channel_string(self):
        tvg_id = f"{self.sport}_{self.sport_channel}"
        tvg_name = tvg_id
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
    schedule, as before: only NBA and NFL games are served.
    """
    schedule_NBA = Schedule_generator_from_calendar_NBA().generate_schedule_from_calendar()
    schedule_MLB = Schedule_generator_from_calendar_MLB().generate_schedule_from_calendar()
    schedule_NFL = Schedule_generator_from_calendar_NFL().generate_schedule_from_calendar()
    return stringify_channel_keys(schedule_NBA | schedule_NFL)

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