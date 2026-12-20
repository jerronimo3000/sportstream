from dataclasses import dataclass
from pathlib import Path
from enum import Enum

# The team name carried by redzone entries: streaming sites spell the
# broadcast "Redzone", "RedZone", or with a network prefix, so entries
# carry this word and card matching is case-insensitive.
REDZONE_TEAM = "Redzone"

class Constants(str,Enum):
    _ignore_ = "relative_path"
    relative_path = Path(__file__).resolve().parent / "data"
    
    schedule_file = relative_path / "schedule.json"
    team_data = relative_path / "team_data.json"