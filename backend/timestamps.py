"""Timestamp parsing, formatting, and validation helpers."""

from __future__ import annotations

import math
import re

_ISO_PART_RE = re.compile(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s?)?", re.IGNORECASE)


def parse_timestamp(value: str | int | float) -> float:
    """Parse a timestamp into non-negative seconds.

    Supported formats:
      - Numbers or numeric strings: "90", "90.5", 90
      - Colon format: "MM:SS", "HH:MM:SS", "MM:SS.mmm"
      - Unit format: "1h2m3s", "2m15s", "45s"
    """
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value < 0:
            raise ValueError("Timestamp must be a non-negative finite number.")
        return round(float(value), 3)

    if not isinstance(value, str):
        raise ValueError("Timestamp must be a string or number.")

    raw = value.strip()
    if not raw:
        raise ValueError("Timestamp cannot be empty.")

    # Plain numeric seconds (e.g. "75" or "75.25")
    try:
        secs = float(raw)
        if not math.isfinite(secs) or secs < 0:
            raise ValueError("Timestamp must be non-negative.")
        return round(secs, 3)
    except ValueError:
        pass

    # Colon format (MM:SS or HH:MM:SS with optional decimal seconds)
    if ":" in raw:
        parts = raw.split(":")
        if len(parts) not in (2, 3):
            raise ValueError(f"Invalid timestamp format: '{raw}'. Use MM:SS or HH:MM:SS.")
        try:
            if len(parts) == 2:
                hours = 0
                minutes = int(parts[0])
                seconds = float(parts[1])
            else:
                hours = int(parts[0])
                minutes = int(parts[1])
                seconds = float(parts[2])
        except ValueError as exc:
            raise ValueError(f"Invalid timestamp numbers in '{raw}'.") from exc

        if hours < 0 or minutes < 0 or seconds < 0:
            raise ValueError("Timestamp values cannot be negative.")
        if minutes >= 60 and len(parts) == 3:
            raise ValueError("Minutes must be between 0 and 59 in HH:MM:SS format.")
        if seconds >= 60:
            raise ValueError("Seconds must be between 0 and 59.999 in colon format.")

        total = hours * 3600 + minutes * 60 + seconds
        return round(total, 3)

    # Human unit format (e.g. "1h2m3s", "2m30s", "45s")
    match = _ISO_PART_RE.fullmatch(raw)
    if match and any(group is not None for group in match.groups()):
        h = int(match.group(1) or 0)
        m = int(match.group(2) or 0)
        s = float(match.group(3) or 0)
        return round(h * 3600 + m * 60 + s, 3)

    raise ValueError(
        f"Unrecognized timestamp '{raw}'. Use HH:MM:SS, MM:SS, seconds (e.g. 90), or 1m30s."
    )


def format_timestamp(seconds: float, include_ms: bool = False) -> str:
    """Format seconds as HH:MM:SS (or MM:SS if under 1 hour)."""
    seconds = max(0.0, float(seconds))
    total_ms = int(round(seconds * 1000))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    h = total_s // 3600
    m = (total_s % 3600) // 60
    s = total_s % 60

    if h > 0:
        base = f"{h:02d}:{m:02d}:{s:02d}"
    else:
        base = f"{m:02d}:{s:02d}"

    if include_ms and ms > 0:
        return f"{base}.{ms:03d}".rstrip("0").rstrip(".")
    return base


def format_ffmpeg_time(seconds: float) -> str:
    """Format seconds strictly as HH:MM:SS.mmm for FFmpeg."""
    seconds = max(0.0, float(seconds))
    total_ms = int(round(seconds * 1000))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    h = total_s // 3600
    m = (total_s % 3600) // 60
    s = total_s % 60
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def format_filename_tag(seconds: float) -> str:
    """Format seconds as a filesystem-safe tag like 01m15s or 1h02m03s."""
    total_s = max(0, int(round(seconds)))
    h = total_s // 3600
    m = (total_s % 3600) // 60
    s = total_s % 60
    if h > 0:
        return f"{h:d}h{m:02d}m{s:02d}s"
    return f"{m:02d}m{s:02d}s"
