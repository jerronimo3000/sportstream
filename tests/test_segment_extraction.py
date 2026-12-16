import gzip
import io
import subprocess

from autodownloader.plugins import extract_ts_from_png_body


def make_ts_segment(packet_count: int = 4) -> bytes:
    """Synthetic MPEG-TS: every 188-byte packet starts with the 0x47 sync byte."""
    packet = bytes([0x47]) + bytes(range(187))
    return packet * packet_count


def png_from_pixels(pixels: bytes) -> bytes:
    """Encode raw RGB24 pixel data as a single-frame PNG via ffmpeg."""
    padded = pixels + b"\x00" * (-len(pixels) % 3)
    width = len(padded) // 3
    process = subprocess.run(
        [
            "ffmpeg", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-video_size", f"{width}x1",
            "-i", "pipe:0", "-frames:v", "1",
            "-f", "image2pipe", "-vcodec", "png", "pipe:1",
        ],
        input=padded,
        capture_output=True,
        check=True,
    )
    return process.stdout


def gzip_bytes(payload: bytes) -> bytes:
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as handle:
        handle.write(payload)
    return buffer.getvalue()


def is_valid_ts(payload: bytes | None) -> bool:
    if payload is None:
        return False
    packets = len(payload) // 188
    hits = sum(1 for index in range(packets) if payload[index * 188] == 0x47)
    return packets > 0 and hits / packets >= 0.9


def test_gzip_wrapped_ts_in_png_is_extracted():
    # The CDN's current disguise: a short header then gzip-compressed TS in the pixels.
    pixels = bytes(range(1, 13)) + gzip_bytes(make_ts_segment())
    body = png_from_pixels(pixels)
    assert is_valid_ts(extract_ts_from_png_body(body))


def test_raw_ts_in_png_is_extracted():
    # The older KWP1 disguise: raw TS after a magic header, no compression.
    pixels = b"KWP1" + len(make_ts_segment()).to_bytes(4, "big") + make_ts_segment()
    body = png_from_pixels(pixels)
    assert is_valid_ts(extract_ts_from_png_body(body))


def test_plain_ts_body_is_extracted():
    assert is_valid_ts(extract_ts_from_png_body(make_ts_segment()))


def test_error_page_returns_none():
    assert extract_ts_from_png_body(b"<html><body>503 service unavailable</body></html>") is None
