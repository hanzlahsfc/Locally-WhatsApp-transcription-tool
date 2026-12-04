"""Tests for timestamp parsing and Apple Core Data epoch conversions."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from wa_transcriber.timeparse import (
    APPLE_EPOCH_OFFSET,
    core_data_to_datetime,
    datetime_to_core_data,
    parse_user_timestamp,
)


class TimeParseTests(unittest.TestCase):
    def test_core_data_roundtrip(self) -> None:
        tz = timezone(timedelta(hours=5))
        dt = datetime(2026, 12, 4, 15, 30, 0, tzinfo=tz)
        core_ts = datetime_to_core_data(dt)
        self.assertAlmostEqual(core_ts, dt.timestamp() - APPLE_EPOCH_OFFSET, places=3)
        restored = core_data_to_datetime(core_ts, tz=tz)
        self.assertEqual(restored, dt)

    def test_iso_and_zulu(self) -> None:
        tz = timezone(timedelta(hours=5))
        now = datetime(2026, 12, 4, 20, 0, 0, tzinfo=tz)

        dt1 = parse_user_timestamp("2026-12-04T15:30:00", now=now)
        self.assertEqual((dt1.year, dt1.month, dt1.day, dt1.hour, dt1.minute), (2026, 12, 4, 15, 30))
        self.assertEqual(dt1.tzinfo, tz)

        dt2 = parse_user_timestamp("2026-12-04T10:30:00Z", now=now)
        self.assertEqual((dt2.hour, dt2.minute), (15, 30))

    def test_12_hour_and_relative_formats(self) -> None:
        tz = timezone(timedelta(hours=5))
        now = datetime(2026, 12, 4, 20, 0, 0, tzinfo=tz)

        cases = [
            ("2026-12-04 3:15 PM", (2026, 12, 4, 15, 15)),
            ("Dec 4 2026 3:15pm", (2026, 12, 4, 15, 15)),
            ("today 3:15pm", (2026, 12, 4, 15, 15)),
            ("yesterday 14:20", (2026, 12, 3, 14, 20)),
            ("15:30", (2026, 12, 4, 15, 30)),
            ("3:15 pm", (2026, 12, 4, 15, 15)),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                dt = parse_user_timestamp(text, now=now)
                self.assertEqual((dt.year, dt.month, dt.day, dt.hour, dt.minute), expected)

    def test_unix_epoch_and_invalid(self) -> None:
        tz = timezone.utc
        now = datetime(2026, 12, 4, 0, 0, 0, tzinfo=tz)
        dt = parse_user_timestamp("1764862200", now=now)
        self.assertEqual(int(dt.timestamp()), 1764862200)

        with self.assertRaises(ValueError):
            parse_user_timestamp("not a valid timestamp", now=now)
        with self.assertRaises(ValueError):
            parse_user_timestamp("   ", now=now)


if __name__ == "__main__":
    unittest.main()
