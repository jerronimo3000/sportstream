import threading
import time

from . import schedule
from .game_data import Schedule_store
from .tvheadend import Tvheadend_epg_pusher


class Daily_schedule_updater:
    """Keeps the in-memory schedule fresh by rebuilding it once a day.

    Each cycle downloads the calendars from the configured sources, rebuilds
    the schedule, rewrites the on-disk artifacts (schedule.json, the channel
    m3u lists, and epg.xml), and swaps the new schedule into the store so
    running consumers pick it up without any disk reads. When an EPG pusher is
    configured, the fresh epg.xml is then delivered to it as well; a failed
    push never fails the refresh, since the EPG is also served over HTTP at
    /epg.xml. A failed cycle keeps the last known-good schedule and retries on
    the next one.
    """

    def __init__(
        self,
        store: Schedule_store,
        epg_pusher: Tvheadend_epg_pusher | None = None,
        refresh_interval_seconds: float = 24 * 60 * 60,
    ):
        self.store = store
        self.epg_pusher = epg_pusher
        self.refresh_interval_seconds = refresh_interval_seconds
        self._thread: threading.Thread | None = None

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def _run_loop(self):
        self.refresh_schedule()
        while True:
            time.sleep(self.refresh_interval_seconds)
            self.refresh_schedule()

    def refresh_schedule(self) -> bool:
        """Run one download-build-write-swap cycle; True when the store was updated."""
        try:
            schedule.download_calendars()
            new_schedule = schedule.build_schedule()
            schedule.write_schedule_files(new_schedule)
        except Exception as e:
            print(f"schedule refresh failed, keeping the current schedule: {e}")
            return False
        self.store.replace_schedule(new_schedule)
        print("schedule refresh complete")
        self._push_epg_to_tvheadend()
        return True

    def _push_epg_to_tvheadend(self):
        """Best-effort EPG delivery; a failed push leaves the HTTP-served EPG intact."""
        if self.epg_pusher is None:
            return
        try:
            self.epg_pusher.push()
            print("epg push to tvheadend complete")
        except Exception as e:
            print(f"epg push to tvheadend failed: {e}")