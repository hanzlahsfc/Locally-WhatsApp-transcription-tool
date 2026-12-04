"""Tests for read-only WhatsApp ChatStorage.sqlite querying."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from wa_transcriber.timeparse import datetime_to_core_data
from wa_transcriber.whatsapp_db import WhatsAppDatabaseNotFoundError, WhatsAppStorage


def create_mock_whatsapp_db(base_dir: Path) -> tuple[Path, Path]:
    db_path = base_dir / "ChatStorage.sqlite"
    media_root = base_dir
    msg_media_dir = media_root / "Message" / "Media" / "15551234567@s.whatsapp.net"
    msg_media_dir.mkdir(parents=True, exist_ok=True)
    audio_file_1 = msg_media_dir / "voice1.opus"
    audio_file_1.write_bytes(b"OggS-mock-audio-1")
    audio_file_2 = msg_media_dir / "voice2.opus"
    audio_file_2.write_bytes(b"OggS-mock-audio-2")

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript(
        """
        CREATE TABLE ZWACHATSESSION (
            Z_PK INTEGER PRIMARY KEY,
            ZCONTACTJID TEXT,
            ZPARTNERNAME TEXT,
            ZLASTMESSAGEDATE REAL
        );
        CREATE TABLE ZWAMEDIAITEM (
            Z_PK INTEGER PRIMARY KEY,
            ZMESSAGE INTEGER,
            ZMEDIALOCALPATH TEXT,
            ZFILESIZE INTEGER,
            ZMOVIEDURATION INTEGER
        );
        CREATE TABLE ZWAGROUPMEMBER (
            Z_PK INTEGER PRIMARY KEY,
            ZMEMBERJID TEXT,
            ZCONTACTNAME TEXT
        );
        CREATE TABLE ZWAPROFILEPUSHNAME (
            Z_PK INTEGER PRIMARY KEY,
            ZJID TEXT,
            ZPUSHNAME TEXT
        );
        CREATE TABLE ZWAMESSAGE (
            Z_PK INTEGER PRIMARY KEY,
            ZCHATSESSION INTEGER,
            ZISFROMME INTEGER,
            ZMESSAGEDATE REAL,
            ZMESSAGETYPE INTEGER,
            ZMEDIAITEM INTEGER,
            ZGROUPMEMBER INTEGER,
            ZFROMJID TEXT,
            ZTEXT TEXT
        );
        """
    )

    tz = timezone(timedelta(hours=5))
    t_ali_1 = datetime_to_core_data(datetime(2026, 12, 4, 15, 15, 0, tzinfo=tz))
    t_ali_2 = datetime_to_core_data(datetime(2026, 12, 4, 15, 22, 0, tzinfo=tz))
    t_ali_out = datetime_to_core_data(datetime(2026, 12, 4, 15, 18, 0, tzinfo=tz))
    t_group = datetime_to_core_data(datetime(2026, 12, 4, 10, 0, 0, tzinfo=tz))

    conn.execute(
        "INSERT INTO ZWACHATSESSION VALUES (1, '15551234567@s.whatsapp.net', 'Ali Khan', ?)",
        (t_ali_2,),
    )
    conn.execute(
        "INSERT INTO ZWACHATSESSION VALUES (2, '999888777@g.us', 'Weekend Trip', ?)",
        (t_group,),
    )
    conn.execute(
        "INSERT INTO ZWAGROUPMEMBER VALUES (10, '15557654321@s.whatsapp.net', 'Sara')"
    )
    conn.execute(
        "INSERT INTO ZWAPROFILEPUSHNAME VALUES (1, '15551234567@s.whatsapp.net', 'Ali K')"
    )

    conn.execute(
        "INSERT INTO ZWAMEDIAITEM VALUES (101, 1, 'Media/15551234567@s.whatsapp.net/voice1.opus', 12000, 14)"
    )
    conn.execute(
        "INSERT INTO ZWAMEDIAITEM VALUES (102, 2, 'Media/15551234567@s.whatsapp.net/voice2.opus', 8000, 9)"
    )
    conn.execute(
        "INSERT INTO ZWAMEDIAITEM VALUES (103, 3, 'Media/999888777@g.us/missing.opus', 5000, 6)"
    )
    conn.execute(
        "INSERT INTO ZWAMEDIAITEM VALUES (104, 4, 'Media/15551234567@s.whatsapp.net/voice2.opus', 9000, 10)"
    )

    # Message 1: incoming from Ali at 15:15 (downloaded)
    conn.execute(
        "INSERT INTO ZWAMESSAGE VALUES (1, 1, 0, ?, 3, 101, NULL, '15551234567@s.whatsapp.net', NULL)",
        (t_ali_1,),
    )
    # Message 2: outgoing to Ali at 15:18 (downloaded)
    conn.execute(
        "INSERT INTO ZWAMESSAGE VALUES (2, 1, 1, ?, 3, 102, NULL, NULL, NULL)",
        (t_ali_out,),
    )
    # Message 3: incoming in group from Sara at 10:00 (NOT downloaded)
    conn.execute(
        "INSERT INTO ZWAMESSAGE VALUES (3, 2, 0, ?, 3, 103, 10, '15557654321@s.whatsapp.net', NULL)",
        (t_group,),
    )
    # Message 4: incoming from Ali at 15:22 (downloaded)
    conn.execute(
        "INSERT INTO ZWAMESSAGE VALUES (4, 1, 0, ?, 3, 104, NULL, '15551234567@s.whatsapp.net', NULL)",
        (t_ali_2,),
    )
    # Message 5: plain text message (should be excluded from voice messages)
    conn.execute(
        "INSERT INTO ZWAMESSAGE VALUES (5, 1, 0, ?, 0, NULL, NULL, '15551234567@s.whatsapp.net', 'Hello')",
        (t_ali_2,),
    )
    conn.commit()
    conn.close()
    return db_path, media_root


class WhatsAppDBTests(unittest.TestCase):
    def test_missing_db_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = WhatsAppStorage(db_path=Path(tmp) / "does_not_exist.sqlite")
            with self.assertRaises(WhatsAppDatabaseNotFoundError):
                storage.list_chats()

    def test_list_chats_and_find_voice_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path, media_root = create_mock_whatsapp_db(Path(tmp))
            storage = WhatsAppStorage(db_path=db_path, media_root=media_root)

            chats = storage.list_chats()
            self.assertEqual(len(chats), 2)
            self.assertEqual(chats[0].name, "Ali Khan")
            self.assertEqual(chats[0].voice_message_count, 3)

            filtered = storage.list_chats(query="5551234567")
            self.assertEqual(len(filtered), 1)
            self.assertEqual(filtered[0].chat_id, 1)

            tz = timezone(timedelta(hours=5))
            target = datetime(2026, 12, 4, 15, 16, 0, tzinfo=tz)
            matches, nearest = storage.find_voice_messages(
                person="Ali",
                target_time=target,
                tolerance_minutes=10,
                direction="incoming",
            )
            self.assertEqual(nearest, [])
            self.assertEqual([m.message_id for m in matches], [1, 4])
            self.assertTrue(matches[0].downloaded)
            self.assertIsNotNone(matches[0].resolved_audio_path)

            # Outside window -> nearest fallback returned
            far_target = datetime(2026, 12, 4, 23, 0, 0, tzinfo=tz)
            matches_far, nearest_far = storage.find_voice_messages(
                person="Ali",
                target_time=far_target,
                tolerance_minutes=5,
                direction="incoming",
            )
            self.assertEqual(matches_far, [])
            self.assertEqual(nearest_far[0].message_id, 4)

            # Group message from Sara is flagged as not downloaded
            sara_matches, _ = storage.find_voice_messages(person="Sara")
            self.assertEqual(len(sara_matches), 1)
            self.assertEqual(sara_matches[0].message_id, 3)
            self.assertFalse(sara_matches[0].downloaded)
            self.assertIsNone(sara_matches[0].resolved_audio_path)


if __name__ == "__main__":
    unittest.main()
