from autodownloader.constants import REDZONE_TEAM
from autodownloader.main import Game_data_manager
from autodownloader.schedule import REDZONE_CHANNEL

def test_nearest_game():
    manager = Game_data_manager("basketball",1)
    print(manager.nearest_game)


def test_nearest_game_on_the_redzone_channel():
    manager = Game_data_manager("football", REDZONE_CHANNEL)
    game = manager.nearest_game
    assert game.team_1 == REDZONE_TEAM
    assert game.league == "NFL"