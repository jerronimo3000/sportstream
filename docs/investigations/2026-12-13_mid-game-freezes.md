# Investigation: mid-game freezes (Dec 12–14, 2026)

Status: **diagnosis complete, fix not implemented.** Open items at the bottom.
Keep this document self-contained; a later session should be able to implement from it
without re-mining logs.

## Established facts (verified — do not re-derive)

- Client = Jellyfin's own ffmpeg on `192.168.50.112`. It GETs the channel playlist
  (`/<sport>/<channel_index>`) and segments (`/playlist/<stream_id>/segments/<id>.ts`),
  plus both m3u channel lists hourly at `:02:08`. No TVHeadend in the playback path.
- Server = this repo, Flask :8900, unit `sportstream`. All requests and app prints are
  appended to `nohup.out` (access log in CST, app prints in UTC; strip ANSI with
  `sed 's/\x1b\[[0-9;]*m//g'`).
- The watchdog already continues segment numbering and PTS from disk across restarts
  within one stream generation. Playlist requests answer 503 + `Retry-After: 5` while
  no stream is ready. Old segments are pruned from the front of `/dev/shm`.

## Symptom

Jellyfin freezes mid-game (30 s – several minutes), sometimes repeatedly; at least one
episode ended with the client dead until the channel was reopened.

## Evidence

Raptors game `11272612132030` (Dec 13, `/basketball/4`, 14:33–17:32 CST):

- 4517 segment fetches, **zero non-200s**; numbering monotonic 1476→1855. The client
  did NOT die during this game.
- Each freeze window maps to a restart storm: quick restarts ×3 reusing a dead source
  URL (~9 s each) → deep restart → provider timeout (`orangecolor.li`, 20 s ×7) →
  provider rejected (`taifood` ×7) → success (`blogs.st`→`mixedshop.pw/list14`).
  Net effect: playlist frozen 30–180 s per source death — that is the perceived freeze.
- Game tail: source fully dead 17:32; playlist frozen ~57 min while client polled every
  ~3 s; 103 wasted restart cycles; clean `game over, shutting down` at schedule end.

Client non-200 histogram (from `nohup.out`):

- 503 bursts — Dec 12: `/development` ×32, `/basketball/1` ×26, `/basketball/5` ×12.
  Dec 13: `/football/3` ×30 (12:07–12:12), `/football/1` ×10 (20:47), `/basketball/2` ×6,
  `/basketball/3` ×3, `/basketball/1` ×1.
- **Dec 14 00:20:04–00:20:12 CST: 192× segment 404s** on
  `/playlist/0032612140120/segments/00002072.ts` (live Bills stream), then 2× 503 on
  `/football/1`. Production proof of the prune/restart 404 race, immediately followed
  by the 503 that kills clients.

## Client behavior matrix (reproduction harness)

Harness: `tools/hls_client_harness/` — `repro.py` (stdlib-only fake server, needs
ffmpeg on PATH) + `www/` (30 fixture segments; `.ts` is gitignored, so `git add -f`
them or regenerate). Modes: `stall`, `503`, `reset`, `reset2`.

| Server behavior                | Client result                     |
|--------------------------------|-----------------------------------|
| Playlist stale, then resumes   | Waits, resumes cleanly            |
| Single 503 on playlist         | Exits; dead until channel reopened|
| Empty 200 playlist             | Waits                             |
| Segment numbering resets       | Polls the missing number forever  |
| Numbering continues, new PTS   | Seamless resume                   |

## Diagnosis

The freezes were **recovery latency** (30 s–3 min of frozen playlist per source
death), not client death during the observed game. The client survives as long as the
playlist keeps updating and numbering never goes backward. Three latent killers remain:
a single 503 ends the client; a numbering reset freezes it; the segment-404 race is
now proven in production (Dec 14 burst).

## Fix plan (NOT implemented; scope undecided)

1. **Layer 1 — continuity + playlist hygiene:** per-channel continuity registry that
   survives `remove_files()` so a new generation continues numbering/PTS; serve an
   empty 200 holding playlist instead of 503 while restarting (preserves the d923cf1
   "no placeholder video" intent); log playlist contents; `Cache-Control: no-cache`.
2. **Layer 2 — faster recovery:** fail-fast quick restarts (died without writing a
   segment → go straight to deep restart instead of reusing the dead URL); sticky
   provider failure memory; `-reconnect` flags on the repackager's source read.
3. **Layer 3 — optional:** zombie back-off (no new segment >5 min → slow re-detect);
   parallel provider detection.

## Open items

- Scope choice (Layer 1 / 1+2 / all) — user has not chosen; ask before implementing.
- Service restart timing — only on user signal; currently `sportstream` runs since
  Dec 13 20:47 CST and was never restarted during this investigation.
- Unexplained episode: an ~849 s gap in segment fetches on `/football/1` during the
  Bills game; the corresponding server window shows only ffmpeg `Packet corrupt`
  noise and zero `[stream_id]` app lines. Not fully diagnosed.