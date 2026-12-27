"""How long a recording is, read from the timestamps inside the file (guide 6.3).

The browser's recorder writes the header before it knows the length, so a WebM or MP4
recording doesn't say how long it is. Each piece of sound in it does carry a time, so
the length is where the last piece ends. No audio is decoded.

The file comes from a student's browser and can hold anything. One that can't be read,
or that claims to be far longer than an answer can be, has no length (None): a missing
length must never stop an answer.
"""

from __future__ import annotations

import struct

# An answer is at most 2 minutes. A longer claim is a broken or made-up file, and would
# use up the day's audio in the AI usage numbers (S9).
MAX_SECONDS = 600.0
# A 2-minute answer has about 6,000 pieces of sound. This stops a file made of millions
# of empty elements from keeping the server busy.
_MAX_ELEMENTS = 100_000

_EBML_MAGIC = b"\x1a\x45\xdf\xa3"
_SEGMENT = 0x18538067
_INFO = 0x1549A966
_TIMECODE_SCALE = 0x2AD7B1
_CLUSTER = 0x1F43B675
_CLUSTER_TIME = 0xE7
_BLOCK_GROUP = 0xA0
_BLOCK = 0xA1
_SIMPLE_BLOCK = 0xA3
_WEBM_CONTAINERS = frozenset({_SEGMENT, _INFO, _CLUSTER, _BLOCK_GROUP})

_MP4_CONTAINERS = frozenset({b"moov", b"trak", b"mdia", b"mvex", b"moof", b"traf"})


def measure_seconds(audio: bytes) -> float | None:
    """The length of a WebM or MP4 recording in seconds, or None when it can't be read."""
    try:
        if audio.startswith(_EBML_MAGIC):
            seconds = _webm_seconds(audio)
        elif audio[4:8] == b"ftyp":
            seconds = _mp4_seconds(audio)
        else:
            return None
    except (ValueError, IndexError, struct.error):
        return None
    if seconds is None or not 0 < seconds <= MAX_SECONDS:
        return None
    return round(seconds, 2)


# WebM ---------------------------------------------------------------------------------


def _webm_number(data: bytes, at: int, *, keep_marker: bool) -> tuple[int, int, bool]:
    """A variable-length number at `at`: its value, its width in bytes, and whether every
    bit is set, which as a size means "not known when this was written"."""
    first = data[at]
    if first == 0:
        raise ValueError("not a WebM number")
    width = 9 - first.bit_length()
    if at + width > len(data):
        raise ValueError("cut off")
    value = int.from_bytes(data[at : at + width], "big")
    ones = (1 << (7 * width)) - 1
    return (value if keep_marker else value & ones), width, (value & ones) == ones


def _webm_seconds(data: bytes) -> float | None:
    scale_ns = 1_000_000
    cluster_time = 0
    first: int | None = None
    last_end_ms = 0.0
    at = 0
    for _ in range(_MAX_ELEMENTS):
        if at >= len(data):
            break
        try:
            element, width, _ = _webm_number(data, at, keep_marker=True)
            at += width
            size, width, unknown = _webm_number(data, at, keep_marker=False)
        except (ValueError, IndexError):
            break  # cut off, or something added after the recording
        at += width
        if element in _WEBM_CONTAINERS:
            continue  # its contents come next
        if unknown or at + size > len(data):
            break
        body = data[at : at + size]
        at += size
        if element == _TIMECODE_SCALE:
            scale_ns = int.from_bytes(body, "big")
        elif element == _CLUSTER_TIME:
            cluster_time = int.from_bytes(body, "big")
        elif element in (_SIMPLE_BLOCK, _BLOCK):
            _, track_width, _ = _webm_number(body, 0, keep_marker=False)
            time = cluster_time + struct.unpack_from(">h", body, track_width)[0]
            if first is None:
                first = time
            start_ms = (time - first) * scale_ns / 1_000_000
            # The track number, 2 bytes of time and 1 of flags come before the sound.
            last_end_ms = max(last_end_ms, start_ms + _opus_ms(body[track_width + 3 :]))
    else:
        return None
    return last_end_ms / 1000 if first is not None else None


def _opus_ms(packet: bytes) -> float:
    """How much sound one Opus packet holds, from its first byte (RFC 6716, section 3.1)."""
    if not packet:
        return 0.0
    config, code = packet[0] >> 3, packet[0] & 3
    if config < 12:
        frame = (10.0, 20.0, 40.0, 60.0)[config % 4]
    elif config < 16:
        frame = (10.0, 20.0)[config % 2]
    else:
        frame = (2.5, 5.0, 10.0, 20.0)[config % 4]
    if code == 3:
        return frame * (packet[1] & 0x3F) if len(packet) > 1 else 0.0
    return frame * (1 if code == 0 else 2)


# MP4 ----------------------------------------------------------------------------------


def _mp4_seconds(data: bytes) -> float | None:
    timescale = 0
    whole_file = 0  # the length in the header; 0 when the file is written in pieces
    default_duration = 0
    piece_duration = 0
    first: int | None = None
    piece_at = 0  # when the piece being read starts; pieces can have gaps between them
    end = 0
    at = 0
    for _ in range(_MAX_ELEMENTS):
        if at + 8 > len(data):
            break
        size, kind = struct.unpack_from(">I4s", data, at)
        header = 8
        if size == 1:
            size = struct.unpack_from(">Q", data, at + 8)[0]
            header = 16
        elif size == 0:
            size = len(data) - at
        if size < header:
            break  # not a box: something added after the recording
        if kind in _MP4_CONTAINERS:
            at += header
            continue  # its contents come next
        body = data[at + header : at + size]
        at += size
        if kind == b"mdhd":
            if body[0] == 1:
                timescale, whole_file = struct.unpack_from(">IQ", body, 20)
            else:
                timescale, whole_file = struct.unpack_from(">II", body, 12)
        elif kind == b"trex":
            default_duration = struct.unpack_from(">I", body, 12)[0]
        elif kind == b"tfhd":
            flags = int.from_bytes(body[1:4], "big")
            offset = 8 + (8 if flags & 0x1 else 0) + (4 if flags & 0x2 else 0)
            piece_duration = (
                struct.unpack_from(">I", body, offset)[0] if flags & 0x8 else default_duration
            )
        elif kind == b"tfdt":
            piece_at = struct.unpack_from(">Q" if body[0] == 1 else ">I", body, 4)[0]
        elif kind == b"trun":
            if first is None:
                first = piece_at
            piece_at += _trun_duration(body, piece_duration)
            end = max(end, piece_at)
    else:
        return None
    if timescale == 0:
        return None
    return (whole_file if first is None else end - first) / timescale


def _trun_duration(body: bytes, default: int) -> int:
    """The total duration of one run of samples."""
    flags = int.from_bytes(body[1:4], "big")
    count = struct.unpack_from(">I", body, 4)[0]
    if not flags & 0x100:
        return count * default
    at = 8 + (4 if flags & 0x1 else 0) + (4 if flags & 0x4 else 0)
    step = 4 * sum(1 for flag in (0x100, 0x200, 0x400, 0x800) if flags & flag)
    if at + count * step > len(body):
        raise ValueError("cut off")
    return sum(struct.unpack_from(">I", body, at + i * step)[0] for i in range(count))
