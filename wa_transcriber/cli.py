"""Command-line interface for WhatsApp Desktop voice message transcription."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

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

    msg_p = sub.add_parser(
        "messages",
        help="List text/image/voice messages from the WhatsApp bridge (chronological)",
    )
    msg_p.add_argument("--person", help="Contact name, group name, or phone number")
    msg_p.add_argument("--timestamp", help="Center a window on this time (e.g. 'today 15:30')")
    msg_p.add_argument("--tolerance-minutes", type=int, default=15)
    msg_p.add_argument("--after", help="Start time filter")
    msg_p.add_argument("--before", help="End time filter")
    msg_p.add_argument("--direction", choices=["all", "incoming", "outgoing"], default="all")
    msg_p.add_argument("--kinds", help="Comma-separated kinds: text,image,audio,document,video")
    msg_p.add_argument("--limit", type=int, default=100)
    msg_p.add_argument("--json", action="store_true", help="Output JSON")

    img_p = sub.add_parser("read-image", help="Download an image message and extract its text (OCR)")
    img_p.add_argument("--message-id", type=int, help="Exact message_id from 'messages'")
    img_p.add_argument("--person", help="Sender/chat name or phone number")
    img_p.add_argument("--timestamp", help="Approximate timestamp of the image")
    img_p.add_argument("--tolerance-minutes", type=int, default=15)
    img_p.add_argument("--prefer-vision", action="store_true", help="Use VISION_API_* endpoint if configured")
    img_p.add_argument("--json", action="store_true", help="Output JSON")

    dg_p = sub.add_parser(
        "digest",
        help="Compile a chat window (text + voice transcripts + image OCR) into one prompt",
    )
    dg_p.add_argument("--person", help="Contact name, group name, or phone number")
    dg_p.add_argument("--after", help="Start time filter (e.g. 'today 00:00', '2026-12-04 12:00')")
    dg_p.add_argument("--before", help="End time filter")
    dg_p.add_argument("--direction", choices=["all", "incoming", "outgoing"], default="all")
    dg_p.add_argument("--limit", type=int, default=200, help="Max messages to include")
    dg_p.add_argument("--goal", help="What the agent should do (e.g. 'fix the website issues requested')")
    dg_p.add_argument("--out", help="Write the digest to this markdown file")
    dg_p.add_argument("--language", help="Optional ISO language code for voice notes (e.g. en, ur)")
    dg_p.add_argument("--model", help="Whisper model name or path")
    dg_p.add_argument("--backend", help="Override Whisper backend")
    dg_p.add_argument("--max-voice", type=int, default=40)
    dg_p.add_argument("--max-images", type=int, default=40)
    dg_p.add_argument("--json", action="store_true", help="Output JSON")

    all_p = sub.add_parser("transcribe-all", help="Transcribe every voice note in a chat or group")
    all_p.add_argument("--person", required=True, help="Contact/group name or phone number")
    all_p.add_argument("--after", help="Start time filter")
    all_p.add_argument("--before", help="End time filter")
    all_p.add_argument("--limit", type=int, default=500)
    all_p.add_argument("--language", help="Optional ISO language code (e.g. en, ur)")
    all_p.add_argument("--model", help="Whisper model name or path (default turbo)")
    all_p.add_argument("--backend", help="Override Whisper backend")
    all_p.add_argument("--task", choices=["transcribe", "translate"], default="transcribe")
    all_p.add_argument("--oldest-first", action="store_true", help="Process oldest notes first")
    all_p.add_argument("--out", help="Write the transcript markdown to this file")
    all_p.add_argument("--json", action="store_true", help="Output JSON")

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
                print(f"Image OCR:          {'available' if res.get('image_ocr') else 'MISSING (pip install winsdk)'}")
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

        if args.command == "messages":
            res = service.list_messages(
                person=args.person,
                timestamp=args.timestamp,
                tolerance_minutes=args.tolerance_minutes,
                after=args.after,
                before=args.before,
                direction=args.direction,
                kinds=args.kinds,
                limit=args.limit,
                db_path=args.db_path,
                media_root=args.media_root,
                transfers_dir=args.transfers_dir,
                bridge_dir=args.bridge_dir,
            )
            if args.json:
                _print_json(res)
            else:
                if not res["messages"]:
                    print("No matching messages found.")
                for m in res["messages"]:
                    preview = (m.get("text") or "").replace("\n", " ").strip()
                    if len(preview) > 90:
                        preview = preview[:87] + "..."
                    dur = f" {m['duration_seconds']}s" if m.get("duration_seconds") else ""
                    needs_media = m["kind"] in ("image", "audio", "document", "video", "sticker")
                    flag = " [media not downloaded]" if needs_media and not m.get("downloaded") else ""
                    print(
                        f"id={m['message_id']} | {m['timestamp_local']} | {m['direction']} | "
                        f"{m['sender_name'] or m['chat_name']} | {m['kind']}{dur}{flag}"
                        + (f" | {preview}" if preview else "")
                    )
            return 0

        if args.command == "read-image":
            res = service.read_image_message(
                message_id=args.message_id,
                person=args.person,
                timestamp=args.timestamp,
                tolerance_minutes=args.tolerance_minutes,
                prefer_vision=args.prefer_vision,
                db_path=args.db_path,
                media_root=args.media_root,
                transfers_dir=args.transfers_dir,
                bridge_dir=args.bridge_dir,
            )
            if args.json:
                _print_json(res)
            elif res["status"] == "ok":
                msg = res.get("message") or {}
                print(f"Image: {res['image_path']}")
                print(f"From: {msg.get('sender_name') or msg.get('chat_name')} ({msg.get('timestamp_local')})")
                print(f"Engine: {res['engine']}")
                print("-" * 60)
                print(res.get("text") or "(no readable text)")
            else:
                print(f"[{res['status']}] {res.get('error', '')}", file=sys.stderr)
                return 1
            return 0

        if args.command == "digest":
            res = service.build_digest(
                person=args.person,
                after=args.after,
                before=args.before,
                direction=args.direction,
                limit=args.limit,
                goal=args.goal,
                language=args.language,
                model=args.model,
                backend=args.backend,
                max_voice=args.max_voice,
                max_images=args.max_images,
                db_path=args.db_path,
                media_root=args.media_root,
                transfers_dir=args.transfers_dir,
                bridge_dir=args.bridge_dir,
            )
            if args.json:
                _print_json(res)
            elif res["status"] == "ok":
                if args.out:
                    out_path = Path(args.out).expanduser()
                    out_path.write_text(res["digest"], encoding="utf-8")
                    print(f"Wrote {res['count']} messages to {out_path}")
                else:
                    print(res["digest"])
            else:
                print(f"[{res['status']}] {res.get('error', '')}", file=sys.stderr)
                return 1
            return 0

        if args.command == "transcribe-all":
            def _progress(i, total, item):
                state = item.get("error") or "transcribed"
                sys.stderr.write(
                    f"[{i}/{total}] {item['timestamp']} | {item['sender']} | {state}\n"
                )
                sys.stderr.flush()

            res = service.transcribe_all_audio(
                person=args.person,
                after=args.after,
                before=args.before,
                limit=args.limit,
                language=args.language,
                model=args.model,
                backend=args.backend,
                task=args.task,
                newest_first=not args.oldest_first,
                db_path=args.db_path,
                media_root=args.media_root,
                transfers_dir=args.transfers_dir,
                bridge_dir=args.bridge_dir,
                progress=_progress,
            )
            if args.json:
                _print_json(res)
            elif args.out:
                out_path = Path(args.out).expanduser()
                out_path.write_text(res["markdown"], encoding="utf-8")
                print(
                    f"Transcribed {res['transcribed']}/{res['total']} voice notes "
                    f"({res['failed']} unavailable) -> {out_path}"
                )
            else:
                print(res["markdown"])
            return 0

    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
