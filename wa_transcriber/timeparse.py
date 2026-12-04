"""Timestamp conversion and flexible user date/time parsing."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, tzinfo

# Seconds between Unix epoch (1970-01-01T00:00:00Z) and Apple Core Data epoch (2001-01-01T00:00:00Z).
APPLE_EPOCH_OFFSET = 978307200

_EPOCH_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_RELATIVE_RE = re.compile(r"^(today|yesterday)(?:\s+(.*))?$", re.IGNORECASE)
_TIME_ONLY_FORMATS = (
    "%H:%M:%S",
    "%H:%M",
    "%I:%M:%S %p",
    "%I:%M %p",
    "%I:%M:%S%p",
    "%I:%M%p",
    "%I %p",
    "%I%p",
)
_FULL_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %I:%M:%S %p",
    "%Y-%m-%d %I:%M %p",
    "%Y-%m-%d %I:%M:%S%p",
    "%Y-%m-%d %I:%M%p",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y %I:%M %p",
    "%m/%d/%Y %I:%M%p",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%b %d %Y %H:%M:%S",
    "%b %d %Y %H:%M",
    "%b %d %Y %I:%M:%S %p",
    "%b %d %Y %I:%M %p",
    "%b %d %Y %I:%M%p",
    "%B %d %Y %H:%M:%S",
    "%B %d %Y %H:%M",
    "%B %d %Y %I:%M %p",
    "%B %d %Y %I:%M%p",
    "%b %d, %Y %H:%M:%S",
    "%b %d, %Y %H:%M",
    "%b %d, %Y %I:%M %p",
    "%b %d, %Y %I:%M%p",
    "%B %d, %Y %I:%M %p",
    "%B %d, %Y %I:%M%p",
)
_MONTH_DAY_TIME_FORMATS = (
    "%b %d %H:%M:%S",
    "%b %d %H:%M",
    "%b %d %I:%M:%S %p",
    "%b %d %I:%M %p",
    "%b %d %I:%M%p",
    "%B %d %H:%M:%S",
    "%B %d %H:%M",
    "%B %d %I:%M %p",
    "%B %d %I:%M%p",
)
_DATE_ONLY_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%b %d %Y",
    "%B %d %Y",
    "%b %d, %Y",
    "%B %d, %Y",
)


def _local_tz(now: datetime | None = None) -> tzinfo:
    if now is not None and now.tzinfo is not None:
        return now.tzinfo
    tz = datetime.now().astimezone().tzinfo
    return tz if tz is not None else timezone.utc


def core_data_to_datetime(ts: float, tz: tzinfo | None = None) -> datetime:
    """Convert an Apple Core Data timestamp (seconds since 2001-01-01 UTC) to local datetime."""
    target_tz = tz if tz is not None else _local_tz()
    unix_ts = float(ts) + APPLE_EPOCH_OFFSET
    return datetime.fromtimestamp(unix_ts, tz=timezone.utc).astimezone(target_tz)


def datetime_to_core_data(dt: datetime) -> float:
    """Convert a datetime (naive assumed local) to Apple Core Data float seconds."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_local_tz())
    return dt.astimezone(timezone.utc).timestamp() - APPLE_EPOCH_OFFSET


def _normalize_whitespace_and_ampm(text: str) -> str:
    cleaned = " ".join(text.strip().split())
    # Normalize lowercase am/pm with optional space so strptime %p matches reliably.
    cleaned = re.sub(r"\b([ap])\.?m\.?\b", lambda m: f"{m.group(1).upper()}M", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(\d)\s*([ap]m)\b", lambda m: f"{m.group(1)} {m.group(2).upper()}", cleaned, flags=re.IGNORECASE)
    return cleaned


def _parse_time_only(text: str) -> datetime | None:
    for fmt in _TIME_ONLY_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def parse_user_timestamp(text: str, now: datetime | None = None) -> datetime:
    """Parse flexible human-readable date/time strings into a timezone-aware local datetime."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Timestamp cannot be empty.")

    local_tz = _local_tz(now)
    ref_now = (now.astimezone(local_tz) if (now and now.tzinfo) else (now.replace(tzinfo=local_tz) if now else datetime.now(local_tz)))
    raw = text.strip()

    # 1. Unix epoch numeric strings
    if _EPOCH_RE.match(raw):
        val = float(raw)
        # Support millisecond epochs too if >= 1e12
        if abs(val) >= 1e12:
            val /= 1000.0
        return datetime.fromtimestamp(val, tz=timezone.utc).astimezone(local_tz)

    # 2. ISO-8601 (handles Z, +HH:MM, T separator, etc.)
    iso_candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(iso_candidate)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=local_tz)
        return parsed.astimezone(local_tz)
    except ValueError:
        pass

    norm = _normalize_whitespace_and_ampm(raw)

    # 3. Relative prefixes: today / yesterday [time]
    rel_match = _RELATIVE_RE.match(norm)
    if rel_match:
        day_word = rel_match.group(1).lower()
        rest = (rel_match.group(2) or "").strip()
        base_date = ref_now.date() - (timedelta(days=1) if day_word == "yesterday" else timedelta(days=0))
        if not rest:
            return datetime(base_date.year, base_date.month, base_date.day, 12, 0, 0, tzinfo=local_tz)
        time_part = _parse_time_only(rest)
        if time_part is not None:
            return datetime(
                base_date.year,
                base_date.month,
                base_date.day,
                time_part.hour,
                time_part.minute,
                time_part.second,
                tzinfo=local_tz,
            )

    # 4. Full date + time formats
    for fmt in _FULL_DATETIME_FORMATS:
        try:
            dt = datetime.strptime(norm, fmt)
            return dt.replace(tzinfo=local_tz)
        except ValueError:
            continue

    # 5. Month + Day + Time (without year -> anchor to ref_now.year)
    for fmt in _MONTH_DAY_TIME_FORMATS:
        try:
            dt = datetime.strptime(norm, fmt)
            return dt.replace(year=ref_now.year, tzinfo=local_tz)
        except ValueError:
            continue

    # 6. Date-only formats (anchor to noon local)
    for fmt in _DATE_ONLY_FORMATS:
        try:
            dt = datetime.strptime(norm, fmt)
            return dt.replace(hour=12, minute=0, second=0, tzinfo=local_tz)
        except ValueError:
            continue

    # 7. Time-only strings (anchor to ref_now's local date)
    time_part = _parse_time_only(norm)
    if time_part is not None:
        return datetime(
            ref_now.year,
            ref_now.month,
            ref_now.day,
            time_part.hour,
            time_part.minute,
            time_part.second,
            tzinfo=local_tz,
        )

    raise ValueError(
        f"Could not parse timestamp '{text}'. Try ISO-8601 (e.g. '2026-12-04 15:30'), "
        "12-hour time (e.g. '2026-12-04 3:15 PM', 'today 3:15pm', 'yesterday 14:20', '15:30'), "
        "or a Unix epoch timestamp."
    )
