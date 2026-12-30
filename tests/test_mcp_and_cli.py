"""End-to-end tests for the MCP stdio server and CLI wrappers."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_transcriber import synthesize_test_audio
from tests.test_whatsapp_db import create_mock_whatsapp_db

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLI_BIN = PROJECT_ROOT / "bin" / "wa-transcribe"
MCP_BIN = PROJECT_ROOT / "bin" / "wa-transcribe-mcp"


class MCPAndCLITests(unittest.TestCase):
    def _setup_fixture_env(self, tmp_path: Path) -> tuple[dict[str, str], Path]:
        db_path, media_root = create_mock_whatsapp_db(tmp_path)
        real_audio = synthesize_test_audio(tmp_path, name="real_voice1")
        # Replace mock voice1.opus bytes with a real playable-by-ffmpeg audio stream
        target_opus = media_root / "Message" / "Media" / "15551234567@s.whatsapp.net" / "voice1.opus"
        target_opus.write_bytes(real_audio.read_bytes())

        env = os.environ.copy()
        env["WHATSAPP_DB_PATH"] = str(db_path)
        env["WHATSAPP_MEDIA_ROOT"] = str(media_root)
        env["WA_TRANSCRIBER_CACHE_DIR"] = str(tmp_path / "cache")
        env["WA_TRANSCRIBER_BACKEND"] = "mock"
        # Fixture timestamps are stored in UTC+5; pin TZ so lookups match on any host.
        env["TZ"] = "Asia/Karachi"
        return env, db_path

    def test_mcp_stdio_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env, _ = self._setup_fixture_env(Path(tmp))

            requests = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test"}},
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "check_setup", "arguments": {}}},
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "list_chats", "arguments": {"query": "Ali"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "find_voice_messages",
                        "arguments": {"person": "Ali", "timestamp": "2026-12-04 15:16"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "transcribe_voice_message",
                        "arguments": {"person": "Ali", "timestamp": "2026-12-04 15:16"},
                    },
                },
            ]
            stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"
            proc = subprocess.run(
                [str(MCP_BIN)],
                input=stdin_payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
            # Notification produces no response -> 6 responses expected
            self.assertEqual(len(lines), 6, msg=proc.stdout)

            responses = [json.loads(ln) for ln in lines]
            by_id = {r["id"]: r for r in responses}

            self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "whatsapp-voice-transcriber")
            tool_names = {t["name"] for t in by_id[2]["result"]["tools"]}
            self.assertEqual(
                tool_names,
                {
                    "list_chats",
                    "find_voice_messages",
                    "transcribe_voice_message",
                    "list_messages",
                    "read_image",
                    "build_prompt",
                    "check_setup",
                },
            )

            setup_payload = json.loads(by_id[3]["result"]["content"][0]["text"])
            self.assertEqual(setup_payload["whatsapp_db_status"], "ok")

            chats_payload = json.loads(by_id[4]["result"]["content"][0]["text"])
            self.assertEqual(chats_payload["count"], 1)

            find_payload = json.loads(by_id[5]["result"]["content"][0]["text"])
            self.assertGreaterEqual(find_payload["count"], 1)

            tr_payload = json.loads(by_id[6]["result"]["content"][0]["text"])
            self.assertEqual(tr_payload["status"], "ok")
            self.assertIn("[mock transcribe", tr_payload["text"])
            self.assertEqual(tr_payload["message"]["message_id"], 1)

    def test_cli_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env, _ = self._setup_fixture_env(Path(tmp))

            doc = subprocess.run(
                [str(CLI_BIN), "doctor", "--json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                check=True,
            )
            doc_data = json.loads(doc.stdout)
            self.assertEqual(doc_data["whatsapp_db_status"], "ok")
            self.assertTrue(doc_data["ffmpeg"])

            chats = subprocess.run(
                [str(CLI_BIN), "chats", "--json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                check=True,
            )
            self.assertEqual(json.loads(chats.stdout)["count"], 2)

            find = subprocess.run(
                [str(CLI_BIN), "find", "--person", "Ali", "--timestamp", "2026-12-04 15:15", "--json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                check=True,
            )
            self.assertEqual(json.loads(find.stdout)["messages"][0]["message_id"], 1)

            tr = subprocess.run(
                [str(CLI_BIN), "transcribe", "--person", "Ali", "--timestamp", "2026-12-04 15:15", "--json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                check=True,
            )
            tr_data = json.loads(tr.stdout)
            self.assertEqual(tr_data["status"], "ok")
            self.assertEqual(tr_data["message"]["message_id"], 1)


if __name__ == "__main__":
    unittest.main()
