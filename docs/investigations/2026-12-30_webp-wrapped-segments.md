# Investigation: WEBP-wrapped segments (Dec 29–30, 2026)

Status: **fix implemented and committed (74ff246).** Live end-to-end verification
pending the next game; open items at the bottom.
Keep this document self-contained; a later session should be able to work from it
without re-mining logs.

## Established facts (verified — do not re-derive)

- The failing provider ("web721", tiktok CDN) disguises every segment as a WEBP:
  RIFF/WEBP with a VP8X chunk at offset 12 (flags byte `0x10` = alpha present),
  canvas dims (little-endian +1) matching the ALPH payload size exactly (e.g.
  1988×1987), an ALPH chunk (filter byte `0x00` + W×H alpha bytes), then a small
  VP8 keyframe chunk. No EXIF, no trailing data. The alpha length is never a
  multiple of 188.
- The alpha plane is **encrypted, not compressed**: IC 0.00391, entropy 8.0,
  uniform byte histogram (min 15126 / max 15740, expected std 124), bit-ones
  0.5, row/column correlation ~0, `0x47` at random baseline, no raw-TS block at
  any mod-188 phase.
- Ruled-out transforms — do not retry: gzip/zstd/brotli/lzma/xz/lz4/deflate;
  repeating-key/additive/chained-XOR; residue-mod-188; fourcc scan; row/column
  transforms; autocorrelation (no periodicity at any lag up to 4096);
  cross-segment XOR; nibble-swap/bit-reverse/invert.
- Not TLS-fingerprint-gated: a headed Chromium receives byte-identical WEBP to
  curl; Accept-header and URL-suffix variants do not change the response.
- The player's own decode pipeline: the kingdome.top embed page (line 113)
  triggers `__installAlpha` (331c770bf09cf77b.js) for channel ids matching
  `/[7-9][0-9]{2}/`; that registers an HLS loader which, for `.image` URLs
  returning RIFF/WEBP, calls `window.__alphaDecodeV3` (f20b8b8d1529c197.js),
  which posts the WEBP bytes to a Web Worker fetched from
  `https://cdn.kingdomelicdn.click/6dcc484868ca1a5c.js?v=1` and gets back
  `decoded_direct` TS.
- That worker is an Emscripten WASM module (`client_media.wasm`, exports
  `sh_client_media_create/input/step/length/output/destroy`), base64-embedded in
  the worker script as `DECODER_BINARY`. The alpha→TS transform is a compiled
  black box inside it; no shipped JS source reveals the algorithm.
- WASM protocol (as driven by the vendored CLI):
  `create(inputLen, startTimeMs)` → handle; `HEAPU8.set(input, input(handle))`;
  loop `step(handle, nowMs)` until state === 1 (state < 0 = invalid media);
  `length(handle)` + `output(handle)` → HEAPU8 slice. The worker's own output
  validation: `376 <= len <= 10230208` and `len % 188 == 0`
  (MAX_TS = 10230208, MAX_IMAGE = 67108864).
- Decoding was verified from real dumps (`11222612300300_dump_*`): outputs
  3948188 and 3689124 bytes, both 300/300 sync bytes at packet boundaries and
  `len % 188 = 0`, packet heads `47 40 11 1d` / `47 40 11 11`; ffprobe reports
  h264 + aac, 42.0 s. Deterministic: identical input → byte-identical output
  (the time argument does not affect the result). ~0.13 s per segment.
- The 1116-style disguise is real and separate: a 1×1 PNG with raw TS appended
  at offset 63. The player's own loader handles it (`u[63] === 0x47` → TS at
  offset 63); our raw-body scan covers it.
- The player's `unwrap()` (c5a9f02_pretty.js) and EasyProxy's
  `_unwrap_image_ts_payload` handle WEBP via EXIF only; neither decodes
  VP8X+ALPH. Confirmed by porting `unwrap()` to Python: it fails on our dumps.
  The WASM path is the only decoder that works.
- The failing provider's live playlist: `https://dovomin.cyou/web721?x=.m3u8`
  with Referer `https://kingdome.top/`. Segment URLs are tiktok-CDN object
  hashes (`~tplv-tiktokx-origin.image`) with signed query params that expire —
  the playlist must be re-fetched fresh; the same URL returns identical bytes
  via curl and browser.
- Plain-TS streams on other providers worked in the same period
  (`11102612300330`, `00242612260115`, `1172612260330`, gumlet CDN) — the
  pipeline itself was healthy; the failure was disguise-specific.
- Stream id format: 4-digit prefix + yymmdd + hhmm. Rejected bodies are dumped
  to `/dev/shm/sportstream/dumps/<stream_id>_dump_<unixtime>.bin`.

## Symptom

Jellyfin "source error" on all live channels of the WEBP provider. No video ever
appears; channels answer 503 indefinitely.

## Evidence

- Every `/source_segment/*` fetch returned 200 with a full body (dumps in
  `/dev/shm/sportstream/dumps/`), but the old `extract_ts_from_png_body`
  rejected every body: a non-PNG body is treated as raw bytes, and the WEBP
  alpha noise contains no gzip stream and no 188-byte TS alignment → None →
  502 → dump → ffmpeg skips every segment → no playlist → the channel route
  answers 503 + `Retry-After: 5` forever → Jellyfin source error.
- The dumps' structure was fully parsed (VP8X/ALPH/VP8 chunks); the alpha
  noise resisted ~15 candidate transforms (see above) before the player bundle
  was traced to the WASM decoder.

## Diagnosis

The extraction layer knew two disguises (plain/gzip TS in PNG pixels; the
`unwrap()` family). The CDN switched to a WEBP whose alpha plane is encrypted
with a scheme only the provider's `client_media.wasm` can open. Rather than
reverse-engineer the compiled transform, we vendored the provider's own decoder
and run it under node — the same bytes the browser player feeds it.

## Fix (implemented — commit 74ff246)

- `src/autodownloader/segment_decoder/player_decoder_worker.js` — the CDN's
  worker script as vendored Dec 30, with a provenance header.
  `src/autodownloader/segment_decoder/decode_segment.js` — node CLI: reads a
  WEBP, patches the worker's `deliveryWorker(createDecoder, __bin);` tail to
  expose the decoder factory, drives the WASM loop, writes the TS.
- `plugins.py`: `extract_ts_from_segment_body` (renamed from
  `extract_ts_from_png_body`) tries a strategy chain —
  `_extract_ts_from_png_pixels` (the existing path, unchanged),
  `_extract_ts_from_webp_wasm` (RIFF/WEBP → node CLI, 60 s timeout),
  `_extract_ts_from_raw_body` (gzip + TS-alignment scan of the body itself).
  When all strategies fail it logs
  `[segment-extract] no strategy recovered TS from a N-byte body: <reasons>`;
  the caller still dumps the rejected body.
- Design requirement honored: new disguises are added as **additional**
  strategies, never replacements.
- node must be on PATH for the WEBP strategy (dev container: /usr/bin/node
  v20.19.2). Without node the strategy logs and fails; the other strategies
  still run.
- Tests: `tests/test_segment_extraction.py` — one test per disguise, the real
  WEBP fixture (`tests/fixtures/webp_segment_body.bin`, 3.9 MB) decoded through
  the actual WASM, and the failure-logging contract. Full suite: 130 passed.
- Incidental: `tests/test_channel_pre_warmer.py` made hermetic — it pinned a
  game that the schedule.json refresh removed and failed even before this fix.

## Re-vendoring the decoder

1. `curl -s 'https://cdn.kingdomelicdn.click/6dcc484868ca1a5c.js?v=1' -o
   src/autodownloader/segment_decoder/player_decoder_worker.js`
   (keep the provenance header lines at the top).
2. Confirm the patch point `deliveryWorker(createDecoder, __bin);` still occurs
   exactly once — `decode_segment.js` replaces that line to expose
   `__createDecoder`/`__decoderBinary`; if the provider changed that tail,
   update the replacement string in `decode_segment.js`.
3. `./venv/bin/python -m pytest tests/ -q` — the WEBP fixture test proves the
   vendored decoder still decodes real bodies.
If the provider ships a new worker URL, find it in the player JS via
`__alphaDecodeV3`; the embed page's channel-id regex decides when it is used.

## Open items

1. **Live end-to-end verification pending.** At investigation time all games
   were over and the provider's playlists 404'd. At the next game, confirm the
   tiktok-CDN channel writes segments (`tail nohup.out`, strip ANSI with
   `sed 's/\x1b\[[0-9;]*m//g'`; channel playlist 200). If it fails, the
   `[segment-extract]` log line plus the dumps directory say why.
2. **Restart-kills-apps mystery** (user deferred — do not investigate without
   being asked): restarting `sportstream` via
   `ssh jmbraun@localhost 'systemctl --user restart sportstream'` kills
   unsloth studio + opencode serve. Findings so far: the unit's ExecStop
   (`podman exec dev pkill -f "venv/bin/python3 run.py"`) pattern matches
   neither app; both apps live in one tmux session "unsloth" inside the dev
   container (pane 1: unsloth studio + llama-server; pane 2: opencode serve →
   opencode-pty → agent shells), cgroups `app.slice/app-tmux.slice/
   tmux-spawn-*.scope`; no OOM in dmesg. `systemctl --user` is reachable from
   **inside** the container via the shared `/run/user/1000`, so a restart needs
   no SSH — the untested hypothesis is that the SSH session lifecycle is the
   killer; test by restarting from inside the container and watching the apps'
   PIDs before/after.
3. The raw-body scan only searches the first 64 KB for TS alignment
   (`TS_ALIGNMENT_SEARCH_LIMIT`, plugins.py) and the WEBP check requires RIFF
   at offset 0. If a dump ever shows TS deeper than 64 KB or a header before
   RIFF, widen those.
4. The vendored worker is a snapshot. If the provider changes the alpha
   transform, the failure is visible (`webp-wasm: ...` log lines) — re-vendor
   per the procedure above.
5. Dec-25 zombie ffmpegs (PIDs 1256207, 1257153) still running; the user has
   not confirmed killing them.
6. The Dec-13 record's 3-layer fix plan is still unimplemented (separate
   problem; see `2026-12-13_mid-game-freezes.md`).