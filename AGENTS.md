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
  (or vice versa) — stop one of them. Logs append to `nohup.out` (gitignored).
- Unit tests: `./venv/bin/python -m pytest tests/ -q` (the whole suite should pass; some tests exercise live data files but need no network or display).

## Import-time side effects — don't import casually

- `json_parse.py` rewrites `data/team_data.json` from `data/sport_data.json` on import.
- `game_data.py` reads `schedule.json` once at import to seed `SCHEDULE_STORE`, the
  in-memory schedule store every consumer reads.
- `schedule.py` is import-safe; its download/build/write side effects live in functions
  (`download_calendars`, `build_schedule`, `write_schedule_files`) and only run when it
  is executed as a script.

`json_parse.py` is the only data-generation script left — never import it from server
or test paths.

## Architecture

- Flow: route `/<sport>/<channel_index>` → `Game_data_manager.nearest_game` →
  `Crackstreams_gy` plugin → `Stream_detector` (Playwright) locates the m3u8 →
  `Stream_repackager_ffmpeg` transmuxes to `/dev/shm/sportstream/<stream_id>/` →
  playlist segment URLs are rewritten to the server's own
  `/playlist/<stream_id>/segments/<id>.ts`.
- Source segments arrive disguised (gzip/TS inside PNG pixels, WEBP with an
  encrypted alpha plane, or TS trailing an image); `extract_ts_from_segment_body`
  (plugins.py) tries a chain of strategies — the PNG-pixel path, the vendored
  player WASM decoder (`segment_decoder/`, runs under **node**, which must stay
  on PATH), and a raw-body TS/gzip scan — logging `[segment-extract]` failure
  reasons when all fail; rejected bodies are dumped to
  `/dev/shm/sportstream/dumps/`. New disguises are added as additional
  strategies, never replacements. Decoder provenance and the re-vendoring
  procedure: `docs/investigations/2026-12-30_webp-wrapped-segments.md`.
- No video is served until the source stream is recognized and ffmpeg has written
  the first playlist: channel routes answer 503 + `Retry-After: 5` until then.
  Clients retry (TVH's `tvhe_pipe_command.sh` loops ffmpeg, so a 503 is just a
  ~2s gap). Once segments exist, a watchdog keeps ffmpeg alive across crashes,
  CDN expiry, and provider rot; restarts continue segment numbering and PTS
  from disk so the player timeline never jumps backward.
- `Stream_detector` picks candidates by URL-suffix + content-type score, sniffing
  bodies for `#EXTM3U` (`MIN_NETWORK_SCORE = 2`), and returns a `Playlist_request`
  (url + cookies + headers) that must be replayed against the CDN.
- Playwright runs **headed** (`headless=False`, `--ozone-platform=x11`);
  `resolve_browser_env()` defaults `DISPLAY=:0` and auto-discovers `XAUTHORITY`.
  Stream detection requires an X display.
- Requires `ffmpeg` on PATH and a writable `/dev/shm` (segment storage; ffmpeg
  self-deletes old segments via `delete_segments`).
- **Hardcoded LAN address** `192.168.50.109:8900` in `Stream_repackager.host_address`
  (plugins.py) and schedule.py m3u generation. A machine/IP change must update
  both of them.
- Data pipeline: `sport_data.json` → `team_data.json` (`Team_data_creator`,
  json_parse.py); ICS calendars → `schedule.json` (`Schedule_generator_*`,
  schedule.py). Schedule shape: `{sport: {"channels": {channel: {"games": [...]}}}}`.
- Schedule freshness: `Daily_schedule_updater` (schedule_updater.py) downloads the
  calendars, rebuilds the schedule, rewrites the on-disk artifacts
  (`schedule.json`, `channels.m3u`, `channels_tv_head_end.m3u`, `epg.xml`), and swaps
  the result into `SCHEDULE_STORE` (game_data.py) once at startup and every 24 h.
  Consumers (`Game_data_manager`, `Channel_pre_warmer`) read the store in memory;
  nothing reads `schedule.json` per request. A failed refresh keeps the last
  known-good schedule and retries next cycle.
- TVHeadend integration: `data/channels_tv_head_end.m3u` pipes through
  `tvhe_pipe_command.sh`, which TVHeadend expects at `/usr/local/bin/tvhe_pipe_command.sh`;
  EPG served at `/epg.xml`.
- `plugins.py` plugins are all async `Site_plugin` subclasses: `Crackstreams_mx`,
  `Crackstreams_gy` (the one wired into `main.py`), and `Development`.

## Repo quirks

- `requirements.txt` is a pip freeze; line 3 editable-installs the package itself
  from the SSH remote (`git+ssh://git@jerro_github/...sportstream.git`). Running
  `pip install -r requirements.txt` will try to clone from there — don't do it blindly.
- Git remote is the SSH alias `jerro_github`.
- `.gitignore` covers `*.mp4`, `*.ts`, `**/*pycache*/`, `src/autodownloader.egg-info/`,
  `nohup.out`, `.pytest_cache/`; `venv/` is ignored by the auto-generated
  `venv/.gitignore`.
- Existing code does not follow the global style guide (e.g., `Game_data_manager`,
  `Crackstreams_gy` snake/Camel mixes). Match local file style when editing; don't
  bulk-rename.

## Investigation records

`docs/investigations/` holds self-contained write-ups of past debugging sessions
(evidence, diagnosis, fix plans). Write the record for an investigation in the
same session that produced the findings, as part of presenting the fix — not
deferred to live verification or later cleanup. Read the relevant one before
working on its area — e.g. `2026-12-13_mid-game-freezes.md` covers the Jellyfin
mid-game freeze diagnosis and the unimplemented 3-layer fix plan
(`tools/hls_client_harness/` reproduces the client-side failure modes it
describes); `2026-12-30_webp-wrapped-segments.md` covers the WEBP-wrapped
segment disguise, the vendored WASM decoder, and the open restart-mystery item.