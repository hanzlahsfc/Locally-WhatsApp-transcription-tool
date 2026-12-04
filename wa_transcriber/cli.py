"""Command-line interface for WhatsApp Desktop voice message transcription."""

from __future__ import annotations

import argparse
import json
import sys

from . import service


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _print_json(data: dict) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wa-transcribe",
        description="Free, offline WhatsApp Desktop voice message finder and transcriber for macOS and Windows (no playback).",
    )
    parser.add_argument("--db", dest="db_path", help="Override path to ChatStorage.sqlite")
    parser.add_argument("--media-root", dest="media_root", help="Override WhatsApp media root directory")
    parser.add_argument(
        "--transfers-dir",
        dest="transfers_dir",
        help="Override Windows WhatsApp shared\\transfers audio directory",
    )
    parser.add_argument(
        "--bridge-dir",
        dest="bridge_dir",
        help="Override WhatsApp companion bridge data directory",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    doc_p = sub.add_parser("doctor", help="Check ffmpeg, Whisper engines, and WhatsApp DB access")
    doc_p.add_argument("--json", action="store_true", help="Output JSON")

    chats_p = sub.add_parser("chats", help="List WhatsApp chats and voice message counts")
    chats_p.add_argument("--query", help="Filter by contact/group name or phone number")
    chats_p.add_argument("--limit", type=int, default=25, help="Max chats to display (default 25)")
    chats_p.add_argument("--json", action="store_true", help="Output JSON")

    find_p = sub.add_parser("find", help="Find voice messages by person and/or timestamp")
    find_p.add_argument("--person", help="Contact name, group name, or phone number")
    find_p.add_argument("--timestamp", help="Approximate timestamp (e.g. '2026-12-04 3:15 PM', 'today 15:30')")
    find_p.add_argument("--tolerance-minutes", type=int, default=15, help="Window (+/- min) around timestamp")
    find_p.add_argument("--after", help="Start time filter")
    find_p.add_argument("--before", help="End time filter")
    find_p.add_argument("--direction", choices=["all", "incoming", "outgoing"], default="all")
    find_p.add_argument("--limit", type=int, default=20)
    find_p.add_argument("--json", action="store_true", help="Output JSON")

    tr_p = sub.add_parser("transcribe", help="Silently transcribe a voice message to text")
    tr_p.add_argument("--message-id", type=int, help="Exact message_id from 'find'")
    tr_p.add_argument("--person", help="Sender/chat name or phone number")
    tr_p.add_argument("--timestamp", help="Approximate timestamp (e.g. 'today 3:15pm', '2026-12-04 15:30')")
    tr_p.add_argument("--audio-file", help="Direct path to an audio file (.opus/.ogg/.m4a/.wav)")
    tr_p.add_argument("--tolerance-minutes", type=int, default=15, help="Window (+/- min) around timestamp")
    tr_p.add_argument("--direction", choices=["incoming", "outgoing", "all"], default="incoming")
    tr_p.add_argument("--language", help="Optional ISO language code (e.g. en, ur, es)")
    tr_p.add_argument("--task", choices=["transcribe", "translate"], default="transcribe")
    tr_p.add_argument("--model", help="Whisper model name or path")
    tr_p.add_argument("--backend", help="Override Whisper backend (mlx-whisper, faster-whisper, openai-whisper, whisper-cpp)")
    tr_p.add_argument("--no-cache", action="store_true", help="Ignore cached transcripts")
    tr_p.add_argument("--json", action="store_true", help="Output JSON")

    return parser


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "doctor":
            res = service.doctor(
                db_path=args.db_path,
                media_root=args.media_root,
                transfers_dir=args.transfers_dir,
                bridge_dir=args.bridge_dir,
            )
            if args.json:
                _print_json(res)
            else:
                ffmpeg_hint = (
                    "MISSING (winget install Gyan.FFmpeg)"
                    if res.get("platform") == "Windows"
                    else "MISSING (brew install ffmpeg)"
                )
                setup_hint = (
                    "NONE (run .\\setup.ps1)"
                    if res.get("platform") == "Windows"
                    else "NONE (run ./setup.sh)"
                )
                print(f"Ready:              {res['ready']}")
                print(f"Platform:           {res['platform']} ({res['architecture']})")
                print(f"Storage mode:       {res['storage_mode']}")
                print(f"Python:             {res['python_version']}")
                print(f"ffmpeg:             {res['ffmpeg'] or ffmpeg_hint}")
                print(f"Whisper backends:   {', '.join(res['whisper_backends']) or setup_hint}")
                if res["storage_mode"] == "windows_transfers":
                    print(
                        f"Transfers dir:      {res['whatsapp_transfers_dir']} [{res['whatsapp_db_status']}]"
                    )
                elif res["storage_mode"] == "bridge":
                    print(
                        f"Bridge dir:         {res['whatsapp_bridge_dir']} [{res['whatsapp_db_status']}]"
                    )
                    print(
                        f"Bridge online:      {res['whatsapp_bridge_online']} ({res['whatsapp_bridge_url']})"
                    )
                else:
                    print(
                        f"WhatsApp DB:        {res['whatsapp_db_path']} [{res['whatsapp_db_status']}]"
                    )
                if res["whatsapp_db_error"]:
                    print(f"\nStorage Note:\n{res['whatsapp_db_error']}")
            return 0

        if args.command == "chats":
            res = service.list_chats(
                query=args.query,
                limit=args.limit,
                db_path=args.db_path,
                media_root=args.media_root,
                transfers_dir=args.transfers_dir,
                bridge_dir=args.bridge_dir,
            )
            if args.json:
                _print_json(res)
            else:
                if not res["chats"]:
                    print("No matching chats found.")
                for c in res["chats"]:
                    print(
                        f"[{c['chat_id']}] {c['name']} ({c['jid']}) | "
                        f"voice_notes={c['voice_message_count']} | last={c['last_message_local']}"
                    )
            return 0

        if args.command == "find":
            res = service.find_voice_messages(
                person=args.person,
                timestamp=args.timestamp,
                tolerance_minutes=args.tolerance_minutes,
                after=args.after,
                before=args.before,
                direction=args.direction,
                limit=args.limit,
                db_path=args.db_path,
                media_root=args.media_root,
                transfers_dir=args.transfers_dir,
                bridge_dir=args.bridge_dir,
            )
            if args.json:
                _print_json(res)
            else:
                if res["messages"]:
                    for m in res["messages"]:
                        dl = "downloaded" if m["downloaded"] else "NOT downloaded"
                        dur = f"{m['duration_seconds']}s" if m["duration_seconds"] is not None else "?"
                        print(
                            f"id={m['message_id']} | {m['timestamp_local']} | {m['direction']} | "
                            f"{m['sender_name'] or m['chat_name']} | {dur} | {dl}"
                        )
                else:
                    print("No voice messages matched that window.")
                    if res["nearest_outside_window"]:
                        print("Nearest messages outside window:")
                        for m in res["nearest_outside_window"]:
                            print(
                                f"  id={m['message_id']} | {m['timestamp_local']} | {m['direction']} | "
                                f"{m['sender_name'] or m['chat_name']}"
                            )
            return 0

        if args.command == "transcribe":
            res = service.transcribe_voice_message(
                message_id=args.message_id,
                person=args.person,
                timestamp=args.timestamp,
                audio_file=args.audio_file,
                tolerance_minutes=args.tolerance_minutes,
                direction=args.direction,
                language=args.language,
                task=args.task,
                model=args.model,
                backend=args.backend,
                use_cache=not args.no_cache,
                db_path=args.db_path,
                media_root=args.media_root,
                transfers_dir=args.transfers_dir,
                bridge_dir=args.bridge_dir,
            )
            if args.json:
                _print_json(res)
            else:
                if res["status"] == "ok":
                    msg = res.get("message")
                    if msg:
                        print(
                            f"From: {msg['sender_name'] or msg['chat_name']} ({msg['timestamp_local']})"
                        )
                    print(f"Engine: {res['engine']} ({res['model']}) | Cached: {res['cached']}")
                    print("-" * 60)
                    print(res["text"])
                else:
                    print(f"[{res['status']}] {res.get('error', '')}", file=sys.stderr)
                    for nm in res.get("nearest_messages", []):
                        print(
                            f"  Nearest: id={nm['message_id']} | {nm['timestamp_local']} | {nm['sender_name'] or nm['chat_name']}",
                            file=sys.stderr,
                        )
                    return 1
            return 0

    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
