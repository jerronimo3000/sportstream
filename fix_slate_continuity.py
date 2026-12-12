#!/usr/bin/env python3
"""Continue TS continuity counters across slate segment files.

ffmpeg's segment muxer restarts every PID's continuity counter at 0 in each
new file. Demuxers that keep per-PID state across segment boundaries (ffmpeg's
hls demuxer, and media-player HLS stacks) flag the resets as corrupt packets.
This rewrites the counters so they run continuously across the whole sequence,
exactly like one uninterrupted transport stream. Idempotent: running it on an
already-fixed directory recomputes the same values.
"""
import sys
from pathlib import Path

PACKET_SIZE = 188
SYNC_BYTE = 0x47


def fix_segment(path: Path, last_cc: dict[int, int]) -> None:
    data = bytearray(path.read_bytes())
    if len(data) % PACKET_SIZE != 0:
        raise SystemExit(f"{path}: size is not a multiple of {PACKET_SIZE}")
    for offset in range(0, len(data), PACKET_SIZE):
        if data[offset] != SYNC_BYTE:
            raise SystemExit(f"{path}: lost sync at offset {offset}")
        pid = ((data[offset + 1] & 0x1F) << 8) | data[offset + 2]
        expected = (last_cc.get(pid, -1) + 1) & 0x0F
        data[offset + 3] = (data[offset + 3] & 0xF0) | expected
        last_cc[pid] = expected
    path.write_bytes(bytes(data))


def fix_directory(segment_dir: Path) -> int:
    segments = sorted(segment_dir.glob("seg_*.ts"))
    if not segments:
        raise SystemExit(f"no segments found in {segment_dir}")
    last_cc: dict[int, int] = {}
    for segment in segments:
        fix_segment(segment, last_cc)
    return len(segments)


if __name__ == "__main__":
    directory = Path(sys.argv[1] if len(sys.argv) > 1 else "slate_segments")
    count = fix_directory(directory)
    print(f"fixed continuity counters in {count} segments")