"""Tests for Windows WhatsApp Desktop shared\\transfers adapter, CLI, and MCP integration."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.test_transcriber import synthesize_test_audio
from wa_transcriber import service
from wa_transcriber.windows_transfers import (
    WindowsTransfersNotFoundError,
    WindowsTransfersStorage,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLI_BIN = PROJECT_ROOT / "bin" / "wa-transcribe"
MCP_BIN = PROJECT_ROOT / "bin" / "wa-transcribe-mcp"


def create_mock_windows_transfers(root: Path) -> Path:
    transfers = root / "5319275A.WhatsAppDesktop_cv1g1gvanyjgm" / "LocalState" / "shared" / "transfers"
    month_dir = transfers / "2026-12"
    ali_dir = transfers / "Ali Khan"
    month_dir.mkdir(parents=True, exist_ok=True)
    ali_dir.mkdir(parents=True, exist_ok=True)

    sample = synthesize_test_audio(root, name="base_sample")
    sample_bytes = sample.read_bytes()

    # File 1: standard WhatsApp Audio filename with explicit date/time in name
    f1 = ali_dir / "WhatsApp Audio 2026-12-04 at 15.15.20.opus"
    f1.write_bytes(sample_bytes)

    # File 2: PTT short filename + explicit mtime
    f2 = month_dir / "PTT-20261204-WA0002.opus"
    f2.write_bytes(sample_bytes)
    t2 = datetime(2026, 12, 4, 22, 12, 0, tzinfo=datetime.now().astimezone().tzinfo).timestamp()
    os.utime(f2, (t2, t2))

    # File 3: generic UUID filename relying on mtime
    f3 = month_dir / "voice-note-generic.opus"
    f3.write_bytes(sample_bytes)
    t3 = datetime(2026, 12, 4, 10, 0, 0, tzinfo=datetime.now().astimezone().tzinfo).timestamp()
    os.utime(f3, (t3, t3))

    return transfers


class WindowsTransfersTests(unittest.TestCase):
    def test_missing_transfers_dir_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = WindowsTransfersStorage(transfers_dir=Path(tmp) / "missing")
            with self.assertRaises(WindowsTransfersNotFoundError):
                storage.list_chats()

    def test_list_find_and_transcribe_windows_transfers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            transfers = create_mock_windows_transfers(tmp_path)
            storage = WindowsTransfersStorage(transfers_dir=transfers)

            chats = storage.list_chats()
            self.assertEqual(len(chats), 2)
            names = {c.name for c in chats}
            self.assertEqual(names, {"Ali Khan", "2026-12"})

            tz = datetime.now().astimezone().tzinfo
            target = datetime(2026, 12, 4, 15, 16, 0, tzinfo=tz)
            matches, nearest = storage.find_voice_messages(
                person="Ali",
                target_time=target,
                tolerance_minutes=10,
            )
            self.assertEqual(nearest, [])
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0].chat_name, "Ali Khan")
            self.assertTrue(matches[0].downloaded)

            # Deterministic ID lookup works across calls
            by_id = storage.get_voice_message_by_id(matches[0].message_id)
            self.assertIsNotNone(by_id)
            self.assertEqual(by_id.resolved_audio_path, matches[0].resolved_audio_path)

            # Outside window -> nearest fallback
            far = datetime(2026, 12, 4, 23, 55, 0, tzinfo=tz)
            far_matches, far_nearest = storage.find_voice_messages(
                target_time=far,
                tolerance_minutes=5,
            )
            self.assertEqual(far_matches, [])
            self.assertGreaterEqual(len(far_nearest), 1)
            self.assertIn("PTT-20261204-WA0002.opus", far_nearest[0].media_local_path or "")

            # Service doctor & transcribe in windows_transfers mode
            doc = service.doctor(transfers_dir=transfers)
            self.assertEqual(doc["storage_mode"], "windows_transfers")
            self.assertEqual(doc["whatsapp_db_status"], "ok")

            os.environ["WA_TRANSCRIBER_CACHE_DIR"] = str(tmp_path / "cache")
            try:
                tr = service.transcribe_voice_message(
                    person="Ali",
                    timestamp="2026-12-04 15:16",
                    backend="mock",
                    transfers_dir=transfers,
                )
                self.assertEqual(tr["status"], "ok")
                self.assertIn("[mock transcribe", tr["text"])
            finally:
                os.environ.pop("WA_TRANSCRIBER_CACHE_DIR", None)

    def test_cli_and_mcp_with_windows_transfers_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            transfers = create_mock_windows_transfers(tmp_path)

            env = os.environ.copy()
            env.pop("WHATSAPP_DB_PATH", None)
            env["WHATSAPP_TRANSFERS_DIR"] = str(transfers)
            env["WA_TRANSCRIBER_CACHE_DIR"] = str(tmp_path / "cache")
            env["WA_TRANSCRIBER_BACKEND"] = "mock"

            doc_proc = subprocess.run(
                [str(CLI_BIN), "doctor", "--json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                check=True,
            )
            doc_data = json.loads(doc_proc.stdout)
            self.assertEqual(doc_data["storage_mode"], "windows_transfers")
            self.assertEqual(doc_data["whatsapp_db_status"], "ok")

            requests = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "win-test"}},
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_chats", "arguments": {}}},
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "transcribe_voice_message",
                        "arguments": {"person": "Ali", "timestamp": "2026-12-04 15:16"},
                    },
                },
            ]
            proc = subprocess.run(
                [str(MCP_BIN)],
                input="\n".join(json.dumps(r) for r in requests) + "\n",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                check=True,
            )
            lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 3, msg=proc.stdout)
            by_id = {r["id"]: r for r in (json.loads(ln) for ln in lines)}
            chats_res = json.loads(by_id[2]["result"]["content"][0]["text"])
            self.assertEqual(chats_res["count"], 2)
            tr_res = json.loads(by_id[3]["result"]["content"][0]["text"])
            self.assertEqual(tr_res["status"], "ok")
            self.assertIn("[mock transcribe", tr_res["text"])


if __name__ == "__main__":
    unittest.main()
