from dataclasses import dataclass
from datetime import datetime,timezone
from .constants import Constants
import json
from functools import cached_property

def load_schedule_from_disk() -> dict:
    with open(Constants.schedule_file, "r") as f:
        data = json.load(f)
    return data

def get_team_data() -> dict:
    with open(Constants.team_data, "r") as f:
        data = json.load(f)
    return data

class Schedule_store:
    """The live schedule, kept in memory so consumers never re-read disk.

    The daily updater swaps in a freshly built schedule via replace_schedule;
    readers take the current reference, so every reader always sees one
    consistent schedule, never a partially updated one.
    """

    def __init__(self, schedule: dict):
        self._schedule = schedule

    def get_schedule(self) -> dict:
        return self._schedule

    def replace_schedule(self, schedule: dict):
        self._schedule = schedule

SCHEDULE_STORE = Schedule_store(load_schedule_from_disk())

def get_schedule() -> dict:
    return SCHEDULE_STORE.get_schedule()

@dataclass
class Game:
    sport: str
    league: str
    team_1: str
    team_2: str
    time_start: datetime
    time_end: datetime
    id: str

class Game_data_manager:
    def __init__(self,sport: str, channel: int, search_time: datetime | None = None):
        self.sport = sport
        self.channel = str(channel)
        self.search_time = search_time if search_time is not None else datetime.now(timezone.utc)
        print(self.search_time)
    
    @property
    def schedule(self):
        return get_schedule()
    
    @cached_property
    def team_data(self):
        return get_team_data()

    def find_possible_games(self):
        games = self.schedule[self.sport]["channels"][self.channel]["games"]
        return games

    @property
    def nearest_game(self):
        games = self.find_possible_games()
        nearest_game = self.sort_games_by_proximity(games)[0]
        league = self.team_data[nearest_game["team_1"]]["league"]
        nearest_game = Game(sport=self.sport,league=league,**nearest_game)
        return nearest_game

    def sort_games_by_proximity(self,games: list[dict]) -> list[dict]:
        time_diff = self.get_time_difference(games)
        sorted_games = [sorted_zipped[0] for sorted_zipped in sorted(zip(games,time_diff),key=lambda x: x[1])]
        return sorted_games

    def get_time_difference(self,games: list[dict]) -> list[float]:
        time_diff = []
        for game in games:
            time_diff_start = abs(self.search_time - datetime.fromisoformat(game["time_start"]))
            time_diff_end = abs(self.search_time - datetime.fromisoformat(game["time_end"]))
            time_diff_min = min(time_diff_start,time_diff_end)
            time_diff.append(time_diff_min)
        return time_diff