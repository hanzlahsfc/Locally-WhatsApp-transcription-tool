"""Tests for the WhatsApp companion bridge storage adapter, on-demand download, CLI, and MCP."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from tests.test_transcriber import synthesize_test_audio
from wa_transcriber import service
from wa_transcriber.bridge_storage import BridgeNotConfiguredError, BridgeStorage

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLI_BIN = PROJECT_ROOT / "bin" / "wa-transcribe"
MCP_BIN = PROJECT_ROOT / "bin" / "wa-transcribe-mcp"


def create_mock_bridge_store(bridge_dir: Path, downloaded_audio_path: Path) -> Path:
    bridge_dir.mkdir(parents=True, exist_ok=True)
    tz = timezone(timedelta(hours=5))
    t_zoujj_1 = datetime(2026, 12, 4, 22, 12, 19, tzinfo=tz).timestamp()
    t_zoujj_2 = datetime(2026, 12, 4, 22, 14, 43, tzinfo=tz).timestamp()
    t_ali_out = datetime(2026, 12, 4, 15, 0, 0, tzinfo=tz).timestamp()

    store = {
        "updated_at": "2026-12-04T22:15:00Z",
        "chats": {
            "120363412339152216@g.us": {
                "jid": "120363412339152216@g.us",
                "name": "ZOUJJ website",
                "last_ts": t_zoujj_2,
            },
            "15551234567@s.whatsapp.net": {
                "jid": "15551234567@s.whatsapp.net",
                "name": "Ali Khan",
                "last_ts": t_ali_out,
            },
        },
        "contacts": {
            "222874677862417@lid": {"jid": "222874677862417@lid", "name": "Tariq"},
        },
        "voice_messages": {
            "WA_MSG_ZOUJJ_1": {
                "wa_id": "WA_MSG_ZOUJJ_1",
                "chat_jid": "120363412339152216@g.us",
                "sender_jid": "222874677862417@lid",
                "sender_name": "Tariq",
                "is_from_me": False,
                "timestamp_unix": t_zoujj_1,
                "duration_seconds": 51,
                "mimetype": "audio/ogg; codecs=opus",
                "ptt": True,
                "audio_path": str(downloaded_audio_path),
            },
            "WA_MSG_ZOUJJ_2": {
                "wa_id": "WA_MSG_ZOUJJ_2",
                "chat_jid": "120363412339152216@g.us",
                "sender_jid": "75532100214952@lid",
                "sender_name": None,
                "is_from_me": False,
                "timestamp_unix": t_zoujj_2,
                "duration_seconds": 86,
                "mimetype": "audio/ogg; codecs=opus",
                "ptt": True,
                "audio_path": None,  # Triggers on-demand POST /download
            },
            "WA_MSG_ALI_OUT": {
                "wa_id": "WA_MSG_ALI_OUT",
                "chat_jid": "15551234567@s.whatsapp.net",
                "sender_jid": None,
                "sender_name": "Me",
                "is_from_me": True,
                "timestamp_unix": t_ali_out,
                "duration_seconds": 12,
                "mimetype": "audio/ogg; codecs=opus",
                "ptt": True,
                "audio_path": str(downloaded_audio_path),
            },
        },
    }
    store_path = bridge_dir / "store.json"
    store_path.write_text(json.dumps(store, indent=2), encoding="utf-8")
    return store_path


class BridgeStorageTests(unittest.TestCase):
    def test_missing_store_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = BridgeStorage(bridge_dir=Path(tmp) / "empty_bridge")
            with self.assertRaises(BridgeNotConfiguredError):
                storage.list_chats()

    def test_bridge_lookup_ondemand_download_cli_and_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bridge_dir = tmp_path / "bridge"
            media_dir = bridge_dir / "media"
            media_dir.mkdir(parents=True, exist_ok=True)

            sample_1 = synthesize_test_audio(media_dir, name="WA_MSG_ZOUJJ_1")
            ondemand_audio = synthesize_test_audio(tmp_path, name="downloaded_on_demand")
            create_mock_bridge_store(bridge_dir, sample_1)

            downloaded_requests: list[str] = []

            class MockBridgeHandler(BaseHTTPRequestHandler):
                def log_message(self, format: str, *args) -> None:  # noqa: A002
                    pass

                def do_GET(self) -> None:  # noqa: N802
                    if self.path == "/health":
                        body = json.dumps({"ok": True, "connected": True, "chats_count": 2}).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self.send_response(404)
                    self.end_headers()

                def do_POST(self) -> None:  # noqa: N802
                    if self.path == "/download":
                        length = int(self.headers.get("Content-Length", "0"))
                        data = json.loads(self.rfile.read(length).decode("utf-8"))
                        wa_id = data["wa_id"]
                        downloaded_requests.append(wa_id)
                        saved_path = media_dir / f"{wa_id}{ondemand_audio.suffix}"
                        saved_path.write_bytes(ondemand_audio.read_bytes())
                        body = json.dumps({"ok": True, "wa_id": wa_id, "audio_path": str(saved_path)}).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self.send_response(404)
                    self.end_headers()

            server = HTTPServer(("127.0.0.1", 0), MockBridgeHandler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            prev_url = os.environ.get("WHATSAPP_BRIDGE_URL")
            prev_cache = os.environ.get("WA_TRANSCRIBER_CACHE_DIR")
            os.environ["WHATSAPP_BRIDGE_URL"] = f"http://127.0.0.1:{port}"
            os.environ["WA_TRANSCRIBER_CACHE_DIR"] = str(tmp_path / "cache")

            try:
                storage = BridgeStorage(bridge_dir=bridge_dir, bridge_url=f"http://127.0.0.1:{port}")
                chats = storage.list_chats(query="Zoujj")
                self.assertEqual(len(chats), 1)
                self.assertEqual(chats[0].name, "ZOUJJ website")
                self.assertEqual(chats[0].voice_message_count, 2)

                # On-demand download triggered automatically for WA_MSG_ZOUJJ_2 (22:14:43 PKT)
                tr = service.transcribe_voice_message(
                    person="Zoujj",
                    timestamp="2026-12-04 22:14:43+05:00",
                    tolerance_minutes=1,
                    backend="mock",
                    bridge_dir=bridge_dir,
                )
                self.assertEqual(tr["status"], "ok")
                self.assertIn("[mock transcribe", tr["text"])
                self.assertEqual(downloaded_requests, ["WA_MSG_ZOUJJ_2"])

                doc = service.doctor(bridge_dir=bridge_dir)
                self.assertEqual(doc["storage_mode"], "bridge")
                self.assertTrue(doc["whatsapp_bridge_online"])
                self.assertEqual(doc["whatsapp_db_status"], "ok")

                # CLI + MCP end-to-end with WHATSAPP_BRIDGE_DIR
                env = os.environ.copy()
                env.pop("WHATSAPP_DB_PATH", None)
                env.pop("WHATSAPP_TRANSFERS_DIR", None)
                env["WHATSAPP_BRIDGE_DIR"] = str(bridge_dir)
                env["WHATSAPP_BRIDGE_URL"] = f"http://127.0.0.1:{port}"
                env["WA_TRANSCRIBER_BACKEND"] = "mock"

                cli_chats = subprocess.run(
                    [str(CLI_BIN), "chats", "--query", "Zoujj", "--json"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                    check=True,
                )
                self.assertEqual(json.loads(cli_chats.stdout)["chats"][0]["name"], "ZOUJJ website")

                requests = [
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "bridge-test"}},
                    },
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "find_voice_messages",
                            "arguments": {"person": "Zoujj", "direction": "incoming"},
                        },
                    },
                ]
                mcp_proc = subprocess.run(
                    [str(MCP_BIN)],
                    input="\n".join(json.dumps(r) for r in requests) + "\n",
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                    check=True,
                )
                lines = [ln for ln in mcp_proc.stdout.splitlines() if ln.strip()]
                self.assertEqual(len(lines), 2)
                find_res = json.loads(json.loads(lines[1])["result"]["content"][0]["text"])
                self.assertEqual(find_res["count"], 2)
            finally:
                server.shutdown()
                server.server_close()
                if prev_url is None:
                    os.environ.pop("WHATSAPP_BRIDGE_URL", None)
                else:
                    os.environ["WHATSAPP_BRIDGE_URL"] = prev_url
                if prev_cache is None:
                    os.environ.pop("WA_TRANSCRIBER_CACHE_DIR", None)
                else:
                    os.environ["WA_TRANSCRIBER_CACHE_DIR"] = prev_cache


if __name__ == "__main__":
    unittest.main()
