from autodownloader.game_data import (
    SCHEDULE_STORE,
    Game_data_manager,
    Schedule_store,
    get_schedule,
    get_team_data,
)


def test_get_schedule_returns_the_seeded_schedule():
    store = Schedule_store({"basketball": {"channels": {}}})
    assert store.get_schedule() == {"basketball": {"channels": {}}}


def test_replace_schedule_swaps_in_a_new_schedule():
    store = Schedule_store({"stale": True})
    store.replace_schedule({"fresh": True})
    assert store.get_schedule() == {"fresh": True}


def test_get_schedule_serves_whatever_the_module_store_holds():
    original = SCHEDULE_STORE.get_schedule()
    try:
        replacement = {"test": {"channels": {}}}
        SCHEDULE_STORE.replace_schedule(replacement)
        assert get_schedule() is replacement
    finally:
        SCHEDULE_STORE.replace_schedule(original)


def test_nearest_game_follows_a_replaced_schedule():
    team_1, team_2 = list(get_team_data())[:2]
    replacement = {
        "basketball": {
            "channels": {
                "1": {
                    "games": [
                        {
                            "team_1": team_1,
                            "team_2": team_2,
                            "time_start": "2026-12-12T22:00:00+00:00",
                            "time_end": "2026-12-13T02:00:00+00:00",
                            "id": "replaced-game",
                        }
                    ]
                }
            }
        }
    }
    original = SCHEDULE_STORE.get_schedule()
    try:
        SCHEDULE_STORE.replace_schedule(replacement)
        game = Game_data_manager("basketball", 1).nearest_game
    finally:
        SCHEDULE_STORE.replace_schedule(original)

    assert game.id == "replaced-game"
    assert game.team_1 == team_1
    assert game.team_2 == team_2