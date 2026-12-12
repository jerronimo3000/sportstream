# AGENTS.md

Sports-stream restreamer: a Flask app (port 8900) that uses Playwright to find m3u8
playlist URLs on streaming sites, repackages them through ffmpeg, and re-serves them
as HLS playlists/channels for TVHeadend/Jellyfin. No README; `pyproject.toml` has no
test/lint/CI config — don't assume tooling commands exist.

## Commands

- Use `./venv/bin/python` (3.13.5). Package is already editable-installed (`.pth` → `src/`); only re-run `pip install -e .` if imports break.
- This repo lives in a rootless-podman/distrobox dev container ("dev") on host `REDEMBER`
  (192.168.50.109, ostree KDE). The container shares the host's PID/network namespaces,
  `/home`, and `/run/user/1000` (uid 1000 == host jmbraun, keep-id). From inside the
  container, `ssh jmbraun@localhost` reaches the host (key auth; the container's
  `~/.ssh/id_ed25519.pub` is in the host's `authorized_keys`). The host's system bus is
  NOT reachable, but `systemctl --user` works via the shared `/run/user/1000/bus`.
- Server is supervised by a host user-level systemd unit: `sportstream.service` (repo copy
  at root, installed at host `~/.config/systemd/user/`). It runs
  `podman exec --user 1000:1000 -w <repo> dev ./venv/bin/python3 run.py` with
  `ExecStartPre=podman start dev` (starts the container if down), `Restart=always`
  (5s), and `ExecStop` pkill (the exec'd process outlives the podman-exec client).
  Manage via `ssh jmbraun@localhost 'systemctl --user {status,stop,start} sportstream'`.
  Unit lifecycle → `journalctl --user -u sportstream`; app output → appended to
  `nohup.out` unbuffered (`PYTHONUNBUFFERED=1`).
- Manual fallback (not supervised): `./start.sh` → `nohup ./venv/bin/python3 run.py`.
  If you start it manually while the service runs, you'll get "Address already in use"
  (or vice versa) — stop one of them. Logs append to `nohup.out`, a tracked ~30MB file —
  never commit its changes.
- Valid unit tests (the only current suite): `./venv/bin/python -m pytest tests/test_stream_detector.py -q`
- `pytest tests/` fails collection: `tests/test_manual_repackage.py` references a `Crackstreams` class that no longer exists. Use `--ignore=tests/test_manual_repackage.py` or `--continue-on-collection-errors`.
- Regenerate fallback video: `./make_slate.sh` (writes `slate.ts`, served at `/unavailable.ts`).

## Tests are mostly stale

Most of `tests/` targets the pre-refactor API (`Stream_manager.stream()`,
`coordinator.stream_managers`, `manager.get_playlist()` — none exist anymore) and/or
requires live network + a GUI display. Failures there are not regressions. Only
`test_stream_detector.py` reflects the current API.

## Import-time side effects — don't import casually

- `json_parse.py` rewrites `data/team_data.json` from `data/sport_data.json` on import.
- `schedule.py` regenerates `data/schedule.json`, `channels.m3u`, `channels_tv_head_end.m3u`, `epg.xml` on import (from `data/*_cal.ics`).
- `stream.py` opens a headed browser and navigates on import; `src/autodownloader/tests.py` runs a live `Stream_manager` loop on import.
- `game_data.py` reads `schedule.json` at import (module-level `SCHEDULE`).

These are data-generation/scratch scripts. Never import them from server or test paths.

## Architecture

- Flow: route `/<sport>/<channel_index>` → `Game_data_manager.nearest_game` →
  `Crackstreams_st` plugin → `Stream_detector` (Playwright) locates the m3u8 →
  `Stream_repackager_ffmpeg` transmuxes to `/dev/shm/sportstream/<stream_id>/` →
  playlist segment URLs are rewritten to the server's own
  `/playlist/<stream_id>/segments/<id>.ts`.
- `Stream_detector` picks candidates by URL-suffix + content-type score, sniffing
  bodies for `#EXTM3U` (`MIN_NETWORK_SCORE = 2`), and returns a `Playlist_request`
  (url + cookies + headers) that must be replayed against the CDN.
- Playwright runs **headed** (`headless=False`, `--ozone-platform=x11`);
  `resolve_browser_env()` defaults `DISPLAY=:0` and auto-discovers `XAUTHORITY`.
  Stream detection requires an X display.
- Requires `ffmpeg` on PATH and a writable `/dev/shm` (segment storage; ffmpeg
  self-deletes old segments via `delete_segments`).
- **Hardcoded LAN address** `192.168.50.109:8900` in `Stream_repackager.host_address`
  (plugins.py), main.py fallback playlists, and schedule.py m3u generation. A
  machine/IP change must update all of them.
- Data pipeline: `sport_data.json` → `team_data.json` (`Team_data_creator`,
  json_parse.py); ICS calendars → `schedule.json` (`Schedule_generator_*`,
  schedule.py). Schedule shape: `{sport: {"channels": {channel: {"games": [...]}}}}`.
- TVHeadend integration: `data/channels_tv_head_end.m3u` pipes through
  `tvhe_pipe_command.sh`, which TVHeadend expects at `/usr/local/bin/tvhe_pipe_command.sh`;
  EPG served at `/epg.xml`.
- `plugins.py` mixes the current async `Site_plugin` hierarchy (`Crackstreams_mx`,
  `Crackstreams_st`) with legacy sync plugins (`Sportsurge`, `Streameast`) that launch
  headed Chrome via `sync_playwright`.

## Repo quirks

- `requirements.txt` is a pip freeze; line 3 editable-installs the package itself
  from the SSH remote (`git+ssh://git@jerro_github/...sportstream.git`). Running
  `pip install -r requirements.txt` will try to clone from there — don't do it blindly.
- Git remote is the SSH alias `jerro_github`.
- `.gitignore` covers only `*.mp4`, `*.ts`, `**/*pycache*/`; `venv/` is ignored by the
  auto-generated `venv/.gitignore`. `src/autodownloader.egg-info/`, `nohup.out`,
  debug screenshots, and `page_content.html` are tracked scratch artifacts.
- Existing code does not follow the global style guide (e.g., `Game_data_manager`,
  `Crackstreams_st` snake/Camel mixes). Match local file style when editing; don't
  bulk-rename.