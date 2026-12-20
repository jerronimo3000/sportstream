import pytest

from autodownloader.constants import REDZONE_TEAM
from autodownloader.plugins import Crackstreams_gy, Crackstreams_mx


class Recording_page:
    def __init__(self):
        self.filters = []

    def locator(self, selector):
        return Recording_locator(self)


class Recording_locator:
    def __init__(self, page):
        self.page = page

    def filter(self, has_text):
        self.page.filters.append(has_text)
        return self

    @property
    def first(self):
        return self


class Stub_game:
    def __init__(self, team_1, team_2):
        self.team_1 = team_1
        self.team_2 = team_2


def recorded_matchers(plugin) -> list:
    page = Recording_page()
    plugin.get_game_card_elem(page)
    return page.filters


@pytest.mark.parametrize("plugin_class", [Crackstreams_gy, Crackstreams_mx])
def test_redzone_entries_match_a_redzone_card(plugin_class):
    plugin = plugin_class(game=Stub_game(REDZONE_TEAM, REDZONE_TEAM))

    matchers = recorded_matchers(plugin)

    assert matchers
    for matcher in matchers:
        assert matcher.search("NFL RedZone")
        assert matcher.search("NFL Redzone")


@pytest.mark.parametrize("plugin_class", [Crackstreams_gy, Crackstreams_mx])
def test_team_matching_ignores_case(plugin_class):
    plugin = plugin_class(game=Stub_game("jets", "cardinals"))

    matchers = recorded_matchers(plugin)

    assert len(matchers) == 2
    assert matchers[0].search("JETS")
    assert matchers[1].search("CARDINALS")