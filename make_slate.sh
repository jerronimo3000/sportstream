#!/bin/bash
# Generates the "Reconnecting..." slate.
#
# Primary output: slate_segments/seg_00000.ts .. seg_00359.ts — one hour of
# 10s segments produced in a single ffmpeg run, so in-band timestamps run
# continuously across files (each segment starts on a keyframe). Players
# fetch them in order via /unavailable/<index>.ts and never see the timeline
# reset, which is what makes the waiting stream look like a healthy live one.
#
# Fallback output: slate.ts (single 10s clip), served by /unavailable.ts.
set -e
cd "$(dirname "$0")"

rm -rf slate_segments
mkdir -p slate_segments
# 1080p High/4.2 matches the typical live stream's codec parameters, so a
# slate-to-stream handoff is not a decoder reinit event for TVHeadend.
ffmpeg -y -v error \
  -f lavfi -i color=c=black:size=1920x1080:rate=30 \
  -f lavfi -i anullsrc=r=48000:cl=stereo \
  -vf "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:text='Reconnecting...':fontcolor=white:fontsize=64:x=(w-text_w)/2:y=(h-text_h)/2" \
  -t 3600 -c:v libx264 -preset superfast -pix_fmt yuv420p \
  -profile:v high -level 4.2 \
  -g 300 -keyint_min 300 -sc_threshold 0 \
  -c:a aac -f segment -segment_time 10 -reset_timestamps 0 -segment_format mpegts \
  slate_segments/seg_%05d.ts

# The segment muxer restarts continuity counters in every file; players that
# keep per-PID state across segment boundaries flag the resets as corruption.
./venv/bin/python fix_slate_continuity.py slate_segments

ffmpeg -y -v error \
  -f lavfi -i color=c=black:size=1920x1080:rate=30 \
  -f lavfi -i anullsrc=r=48000:cl=stereo \
  -vf "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:text='Reconnecting...':fontcolor=white:fontsize=64:x=(w-text_w)/2:y=(h-text_h)/2" \
  -t 10 -c:v libx264 -preset superfast -pix_fmt yuv420p -profile:v high -level 4.2 -c:a aac -f mpegts slate.ts

echo "generated $(ls slate_segments | wc -l) segments + slate.ts"