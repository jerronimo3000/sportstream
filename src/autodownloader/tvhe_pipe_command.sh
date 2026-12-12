#!/bin/sh
# TVH pipe command: repackage a sportstream HLS playlist into a continuous
# MPEG-TS pipe for TVHeadend.
#
# Self-healing: ffmpeg runs inside a loop, so this script (and the pipe TVH
# holds open) never exits. If ffmpeg dies — server restart, corrupt segment,
# slate-to-stream handoff — the wrapper restarts it within ~2s and TVH sees a
# brief gap instead of a dead channel that needs a manual restart. When TVH
# stops the channel it kills this script; the trap forwards the kill to ffmpeg
# so no orphan process is left behind.
FFMPEG=/usr/bin/ffmpeg
INPUT="$1"
child=""

cleanup() {
    if [ -n "$child" ]; then
        kill "$child" 2>/dev/null
    fi
    exit 0
}
trap cleanup TERM INT HUP

while :; do
    "$FFMPEG" -hide_banner -nostdin -loglevel warning \
        -reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 \
        -rw_timeout 8000000 -fflags +genpts \
        -i "$INPUT" \
        -codec copy -avoid_negative_ts make_zero \
        -mpegts_flags +resend_headers -f mpegts pipe:1 &
    child=$!
    wait "$child"
    child=""
    sleep 2
done