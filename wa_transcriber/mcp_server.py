"""Zero-dependency MCP stdio JSON-RPC 2.0 server for WhatsApp voice transcription."""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any

from . import __version__, service

DEFAULT_PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_chats",
        "description": (
            "List WhatsApp chats and groups (from Mac WhatsApp Desktop or the local companion bridge on Windows) "
            "optionally filtered by name, group, or phone number."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Optional contact name, group name, or phone number substring.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of chats to return (default 25).",
                    "default": 25,
                },
            },
        },
    },
    {
        "name": "find_voice_messages",
        "description": (
            "Search WhatsApp Desktop voice messages by person (name/phone/group), timestamp, or date range. "
            "Returns message_id, sender, local timestamp, duration, and whether the audio file is downloaded on disk."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "person": {
                    "type": "string",
                    "description": "Contact name, group name, or phone number.",
                },
                "timestamp": {
                    "type": "string",
                    "description": (
                        "Approximate date/time, e.g. '2026-12-04 15:30', 'today 3:15pm', "
                        "'yesterday 14:00', or '15:30'."
                    ),
                },
                "tolerance_minutes": {
                    "type": "integer",
                    "description": "Search window (+/- minutes) around timestamp (default 15).",
                    "default": 15,
                },
                "after": {
                    "type": "string",
                    "description": "Only return voice messages at or after this time.",
                },
                "before": {
                    "type": "string",
                    "description": "Only return voice messages at or before this time.",
                },
                "direction": {
                    "type": "string",
                    "enum": ["all", "incoming", "outgoing"],
                    "description": "Filter by incoming, outgoing, or all (default 'all').",
                    "default": "all",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum messages to return (default 20).",
                    "default": 20,
                },
            },
        },
    },
    {
        "name": "transcribe_voice_message",
        "description": (
            "Transcribe a WhatsApp voice message offline into text without playing any audio. "
            "Lookup by message_id, by person + timestamp, or directly by audio_file path."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "message_id": {
                    "type": "integer",
                    "description": "Exact message_id returned by find_voice_messages.",
                },
                "person": {
                    "type": "string",
                    "description": "Sender/chat name or phone number (e.g. 'Ali' or '+15551234567').",
                },
                "timestamp": {
                    "type": "string",
                    "description": (
                        "Approximate timestamp of the voice message, e.g. '2026-12-04 3:15 PM', "
                        "'today 15:15', or '15:15'."
                    ),
                },
                "tolerance_minutes": {
                    "type": "integer",
                    "description": "Match window (+/- minutes) around timestamp (default 15).",
                    "default": 15,
                },
                "direction": {
                    "type": "string",
                    "enum": ["incoming", "outgoing", "all"],
                    "description": "Direction filter when searching by person/timestamp (default 'incoming').",
                    "default": "incoming",
                },
                "audio_file": {
                    "type": "string",
                    "description": "Optional direct path to an exported .opus/.ogg/.m4a audio file.",
                },
                "language": {
                    "type": "string",
                    "description": "Optional ISO language code (e.g. 'en', 'ur', 'es'). Auto-detected if omitted.",
                },
                "task": {
                    "type": "string",
                    "enum": ["transcribe", "translate"],
                    "description": "'transcribe' in original language (default) or 'translate' to English.",
                    "default": "transcribe",
                },
                "model": {
                    "type": "string",
                    "description": "Optional Whisper model name (e.g. 'base', 'small', 'large-v3-turbo').",
                },
                "use_cache": {
                    "type": "boolean",
                    "description": "Reuse cached local transcripts when available (default true).",
                    "default": True,
                },
            },
        },
    },
    {
        "name": "list_messages",
        "description": (
            "List WhatsApp messages of any kind (text, image, voice, document) in chronological order, "
            "optionally filtered by person/group and time window. Use this to read a thread before acting on it."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "person": {
                    "type": "string",
                    "description": "Contact name, group name, or phone number.",
                },
                "after": {"type": "string", "description": "Only messages at/after this time (e.g. 'today 00:00')."},
                "before": {"type": "string", "description": "Only messages at/before this time."},
                "direction": {
                    "type": "string",
                    "enum": ["all", "incoming", "outgoing"],
                    "default": "all",
                },
                "kinds": {
                    "type": "string",
                    "description": "Comma-separated kinds: text,image,audio,document,video.",
                },
                "limit": {"type": "integer", "default": 100},
            },
        },
    },
    {
        "name": "read_image",
        "description": (
            "Download a WhatsApp image message and extract its text offline (Windows OCR). "
            "Useful for screenshots of website issues, forms, or errors."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "message_id": {"type": "integer", "description": "Exact message_id from list_messages."},
                "person": {"type": "string", "description": "Sender/chat name or phone number."},
                "timestamp": {"type": "string", "description": "Approximate timestamp of the image."},
                "tolerance_minutes": {"type": "integer", "default": 15},
            },
        },
    },
    {
        "name": "build_prompt",
        "description": (
            "Compile a WhatsApp thread window into a single prompt/context document: text messages verbatim, "
            "voice notes transcribed offline, image screenshots OCR'd. Pass 'goal' to state what the agent "
            "should do with the material (e.g. 'fix the website issues the client reported')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "person": {"type": "string", "description": "Contact name, group name, or phone number."},
                "after": {"type": "string", "description": "Start of window (e.g. 'today 00:00')."},
                "before": {"type": "string", "description": "End of window."},
                "direction": {"type": "string", "enum": ["all", "incoming", "outgoing"], "default": "all"},
                "limit": {"type": "integer", "default": 200},
                "goal": {"type": "string", "description": "What the agent should accomplish."},
                "language": {"type": "string", "description": "Optional ISO language for voice notes (en, ur, ...)."},
                "max_voice": {"type": "integer", "default": 40},
                "max_images": {"type": "integer", "default": 40},
            },
        },
    },
    {
        "name": "check_setup",
        "description": (
            "Check whether ffmpeg, a local Whisper transcription engine, and WhatsApp Desktop storage "
            "are properly configured and readable on this Mac or Windows PC."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


def _write_message(payload: dict[str, Any]) -> None:
    line = json.dumps(payload, ensure_ascii=False)
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _error_response(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def _dispatch_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "check_setup":
        return service.doctor()
    if name == "list_chats":
        return service.list_chats(
            query=args.get("query"),
            limit=int(args.get("limit", 25)),
        )
    if name == "find_voice_messages":
        return service.find_voice_messages(
            person=args.get("person"),
            timestamp=args.get("timestamp"),
            tolerance_minutes=int(args.get("tolerance_minutes", 15)),
            after=args.get("after"),
            before=args.get("before"),
            direction=str(args.get("direction", "all")),
            limit=int(args.get("limit", 20)),
        )
    if name == "transcribe_voice_message":
        return service.transcribe_voice_message(
            message_id=args.get("message_id"),
            person=args.get("person"),
            timestamp=args.get("timestamp"),
            audio_file=args.get("audio_file"),
            tolerance_minutes=int(args.get("tolerance_minutes", 15)),
            direction=str(args.get("direction", "incoming")),
            language=args.get("language"),
            task=str(args.get("task", "transcribe")),
            model=args.get("model"),
            use_cache=bool(args.get("use_cache", True)),
        )
    if name == "list_messages":
        return service.list_messages(
            person=args.get("person"),
            after=args.get("after"),
            before=args.get("before"),
            direction=str(args.get("direction", "all")),
            kinds=args.get("kinds"),
            limit=int(args.get("limit", 100)),
        )
    if name == "read_image":
        return service.read_image_message(
            message_id=args.get("message_id"),
            person=args.get("person"),
            timestamp=args.get("timestamp"),
            tolerance_minutes=int(args.get("tolerance_minutes", 15)),
        )
    if name == "build_prompt":
        return service.build_digest(
            person=args.get("person"),
            after=args.get("after"),
            before=args.get("before"),
            direction=str(args.get("direction", "all")),
            limit=int(args.get("limit", 200)),
            goal=args.get("goal"),
            language=args.get("language"),
            max_voice=int(args.get("max_voice", 40)),
            max_images=int(args.get("max_images", 40)),
        )
    raise ValueError(f"Unknown tool: {name}")


def handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    # Notifications have no 'id' and must not elicit a response.
    if req_id is None:
        return None

    if method == "initialize":
        client_version = params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_version,
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": "whatsapp-voice-transcriber",
                    "version": __version__,
                },
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not isinstance(arguments, dict):
            return _error_response(req_id, -32602, "Invalid params for tools/call")
        try:
            result = _dispatch_tool(tool_name, arguments)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result, indent=2, ensure_ascii=False),
                        }
                    ],
                    "isError": False,
                },
            }
        except Exception as exc:
            sys.stderr.write(f"[mcp tool error] {tool_name}: {exc}\n")
            traceback.print_exc(file=sys.stderr)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            }

    return _error_response(req_id, -32601, f"Method not found: {method}")


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> int:
    _ensure_utf8_stdio()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            _write_message(_error_response(None, -32700, f"Parse error: {exc}"))
            continue
        if not isinstance(req, dict):
            _write_message(_error_response(None, -32600, "Invalid Request"))
            continue
        response = handle_request(req)
        if response is not None:
            _write_message(response)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
