"""Shared orchestration layer used by both the CLI and MCP server."""

from __future__ import annotations

import os
import platform
import sys
from datetime import datetime, timedelta
from pathlib import Path

from .bridge_storage import (
    BridgeNotConfiguredError,
    BridgeStorage,
    default_bridge_dir,
)
from .cache import TranscriptCache
from .ocr import extract_text as extract_image_text_raw, ocr_engine_available
from .timeparse import parse_user_timestamp
from .transcriber import (
    detect_available_backends,
    find_ffmpeg,
    transcribe_audio,
)
from .whatsapp_db import (
    ChatMessage,
    WhatsAppAccessError,
    WhatsAppDatabaseNotFoundError,
    WhatsAppStorage,
    default_db_path,
    default_media_root,
)
from .windows_transfers import (
    WindowsTransfersNotFoundError,
    WindowsTransfersStorage,
    find_default_windows_transfers_dir,
)


def _resolve_storage(
    db_path: Path | str | None = None,
    media_root: Path | str | None = None,
    transfers_dir: Path | str | None = None,
    bridge_dir: Path | str | None = None,
) -> tuple[str, WhatsAppStorage | WindowsTransfersStorage | BridgeStorage]:
    if db_path or os.environ.get("WHATSAPP_DB_PATH"):
        return "sqlite", WhatsAppStorage(db_path=db_path, media_root=media_root)
    if bridge_dir or os.environ.get("WHATSAPP_BRIDGE_DIR"):
        return "bridge", BridgeStorage(bridge_dir=bridge_dir)
    if transfers_dir or os.environ.get("WHATSAPP_TRANSFERS_DIR"):
        return "windows_transfers", WindowsTransfersStorage(transfers_dir=transfers_dir)
    if platform.system() == "Windows":
        if (default_bridge_dir() / "store.json").is_file():
            return "bridge", BridgeStorage()
        win_transfers = find_default_windows_transfers_dir()
        if win_transfers is not None and win_transfers.is_dir():
            return "windows_transfers", WindowsTransfersStorage(transfers_dir=win_transfers)
        return "bridge", BridgeStorage()
    return "sqlite", WhatsAppStorage(db_path=db_path, media_root=media_root)


def doctor(
    db_path: Path | str | None = None,
    media_root: Path | str | None = None,
    transfers_dir: Path | str | None = None,
    bridge_dir: Path | str | None = None,
) -> dict:
    """Check runtime environment, ffmpeg, local Whisper backends, and WhatsApp storage access."""
    mode, storage = _resolve_storage(
        db_path=db_path,
        media_root=media_root,
        transfers_dir=transfers_dir,
        bridge_dir=bridge_dir,
    )
    ffmpeg_path = find_ffmpeg()
    backends = detect_available_backends()

    db_status = "ok"
    db_error: str | None = None
    chat_count: int | None = None
    bridge_health: dict | None = None
    if isinstance(storage, BridgeStorage):
        bridge_health = storage.check_bridge_health()

    try:
        chats = storage.list_chats(limit=5)
        chat_count = len(chats)
    except WhatsAppAccessError as exc:
        db_status = "permission_denied"
        db_error = str(exc)
    except BridgeNotConfiguredError as exc:
        if bridge_health and bridge_health.get("ok"):
            db_status = "ok"
            chat_count = int(bridge_health.get("chats_count") or 0)
        else:
            db_status = "not_found"
            db_error = str(exc)
    except (WhatsAppDatabaseNotFoundError, WindowsTransfersNotFoundError) as exc:
        db_status = "not_found"
        db_error = str(exc)
    except PermissionError as exc:
        db_status = "permission_denied"
        db_error = str(exc)
    except Exception as exc:
        db_status = "error"
        db_error = str(exc)

    ready = bool(ffmpeg_path) and bool(backends) and db_status == "ok"
    resolved_db_str: str | None = None
    resolved_media_str: str | None = None
    resolved_transfers_str: str | None = None
    resolved_bridge_dir: str | None = None
    resolved_bridge_url: str | None = None
    bridge_online: bool | None = None

    if isinstance(storage, WindowsTransfersStorage):
        resolved_transfers_str = str(storage.transfers_dir) if storage.transfers_dir else None
    elif isinstance(storage, BridgeStorage):
        resolved_bridge_dir = str(storage.bridge_dir)
        resolved_bridge_url = storage.bridge_url
        bridge_online = bool(bridge_health and bridge_health.get("ok"))
    else:
        resolved_db = Path(db_path).expanduser() if db_path else default_db_path()
        resolved_media = Path(media_root).expanduser() if media_root else default_media_root(resolved_db)
        resolved_db_str = str(resolved_db)
        resolved_media_str = str(resolved_media)

    return {
        "ready": ready,
        "platform": platform.system(),
        "storage_mode": mode,
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "architecture": platform.machine(),
        "ffmpeg": ffmpeg_path,
        "whisper_backends": backends,
        "image_ocr": ocr_engine_available(),
        "whatsapp_db_path": resolved_db_str,
        "whatsapp_media_root": resolved_media_str,
        "whatsapp_transfers_dir": resolved_transfers_str,
        "whatsapp_bridge_dir": resolved_bridge_dir,
        "whatsapp_bridge_url": resolved_bridge_url,
        "whatsapp_bridge_online": bridge_online,
        "whatsapp_db_status": db_status,
        "whatsapp_db_error": db_error,
        "sample_chats_visible": chat_count,
    }


def list_chats(
    query: str | None = None,
    limit: int = 25,
    db_path: Path | str | None = None,
    media_root: Path | str | None = None,
    transfers_dir: Path | str | None = None,
    bridge_dir: Path | str | None = None,
) -> dict:
    _, storage = _resolve_storage(
        db_path=db_path,
        media_root=media_root,
        transfers_dir=transfers_dir,
        bridge_dir=bridge_dir,
    )
    chats = storage.list_chats(query=query, limit=limit)
    return {
        "count": len(chats),
        "chats": [c.to_dict() for c in chats],
    }


def find_voice_messages(
    person: str | None = None,
    timestamp: str | None = None,
    tolerance_minutes: int = 15,
    after: str | None = None,
    before: str | None = None,
    direction: str = "all",
    limit: int = 20,
    db_path: Path | str | None = None,
    media_root: Path | str | None = None,
    transfers_dir: Path | str | None = None,
    bridge_dir: Path | str | None = None,
) -> dict:
    _, storage = _resolve_storage(
        db_path=db_path,
        media_root=media_root,
        transfers_dir=transfers_dir,
        bridge_dir=bridge_dir,
    )
    target_dt = parse_user_timestamp(timestamp) if timestamp else None
    after_dt = parse_user_timestamp(after) if after else None
    before_dt = parse_user_timestamp(before) if before else None

    matches, nearest = storage.find_voice_messages(
        person=person,
        target_time=target_dt,
        tolerance_minutes=tolerance_minutes,
        after=after_dt,
        before=before_dt,
        direction=direction,
        limit=limit,
    )
    return {
        "query": {
            "person": person,
            "timestamp": timestamp,
            "parsed_timestamp": target_dt.isoformat() if target_dt else None,
            "tolerance_minutes": tolerance_minutes,
            "direction": direction,
        },
        "count": len(matches),
        "messages": [m.to_dict() for m in matches],
        "nearest_outside_window": [m.to_dict() for m in nearest],
    }


def transcribe_voice_message(
    message_id: int | None = None,
    person: str | None = None,
    timestamp: str | None = None,
    audio_file: str | None = None,
    tolerance_minutes: int = 15,
    direction: str = "incoming",
    language: str | None = None,
    task: str = "transcribe",
    model: str | None = None,
    backend: str | None = None,
    use_cache: bool = True,
    db_path: Path | str | None = None,
    media_root: Path | str | None = None,
    transfers_dir: Path | str | None = None,
    bridge_dir: Path | str | None = None,
) -> dict:
    cache = TranscriptCache()

    if audio_file:
        result = transcribe_audio(
            audio_path=audio_file,
            model=model,
            language=language,
            task=task,
            backend=backend,
            cache=cache,
            use_cache=use_cache,
        )
        return {
            "status": "ok",
            "text": result.text,
            "language": result.language,
            "segments": result.segments,
            "engine": result.engine,
            "model": result.model,
            "cached": result.cached,
            "audio_sha256": result.audio_sha256,
            "audio_file": str(Path(audio_file).expanduser()),
            "message": None,
            "other_nearby_messages": [],
        }

    _, storage = _resolve_storage(
        db_path=db_path,
        media_root=media_root,
        transfers_dir=transfers_dir,
        bridge_dir=bridge_dir,
    )
    nearby: list[dict] = []

    if message_id is not None:
        matched = storage.get_voice_message_by_id(int(message_id))
        if matched is None:
            return {
                "status": "not_found",
                "error": f"No voice message found with message_id={message_id}.",
            }
    elif person is not None or timestamp is not None:
        target_dt = parse_user_timestamp(timestamp) if timestamp else None
        matches, nearest = storage.find_voice_messages(
            person=person,
            target_time=target_dt,
            tolerance_minutes=tolerance_minutes,
            direction=direction,
            limit=10,
        )
        # If user asked with default 'incoming' and none existed, check 'all' as a helpful fallback.
        if not matches and not nearest and direction == "incoming":
            matches, nearest = storage.find_voice_messages(
                person=person,
                target_time=target_dt,
                tolerance_minutes=tolerance_minutes,
                direction="all",
                limit=10,
            )

        if not matches:
            return {
                "status": "not_found_in_window",
                "error": (
                    "No matching voice message found within "
                    f"+/- {tolerance_minutes} minutes."
                    if target_dt
                    else "No matching voice message found."
                ),
                "query": {
                    "person": person,
                    "timestamp": timestamp,
                    "parsed_timestamp": target_dt.isoformat() if target_dt else None,
                    "tolerance_minutes": tolerance_minutes,
                    "direction": direction,
                },
                "nearest_messages": [m.to_dict() for m in nearest],
            }

        matched = matches[0]
        nearby = [m.to_dict() for m in matches[1:5]]
    else:
        raise ValueError(
            "Provide at least one selector: message_id, person/timestamp, or audio_file."
        )

    if (not matched.downloaded or not matched.resolved_audio_path) and isinstance(storage, BridgeStorage):
        matched = storage.ensure_downloaded(matched)

    if not matched.downloaded or not matched.resolved_audio_path:
        if isinstance(storage, BridgeStorage):
            err_detail = storage.last_download_error or (
                "Start the companion bridge (wa-bridge) so it can download this voice note."
            )
        else:
            err_detail = (
                "The voice message record exists in WhatsApp Desktop's database, "
                "but its audio file has not been downloaded to disk yet. "
                "Open the chat in WhatsApp Desktop (no need to press play) or enable "
                "WhatsApp Settings -> Storage and Data -> Auto-Download Audio."
            )
        return {
            "status": "audio_not_downloaded",
            "error": err_detail,
            "message": matched.to_dict(),
            "other_nearby_messages": nearby,
        }

    result = transcribe_audio(
        audio_path=matched.resolved_audio_path,
        model=model,
        language=language,
        task=task,
        backend=backend,
        cache=cache,
        use_cache=use_cache,
    )
    return {
        "status": "ok",
        "text": result.text,
        "language": result.language,
        "segments": result.segments,
        "engine": result.engine,
        "model": result.model,
        "cached": result.cached,
        "audio_sha256": result.audio_sha256,
        "message": matched.to_dict(),
        "other_nearby_messages": nearby,
    }


# ---------------------------------------------------------------------------
# Text / image / voice digest support (companion bridge)
# ---------------------------------------------------------------------------


def _require_bridge_storage(
    db_path: Path | str | None = None,
    media_root: Path | str | None = None,
    transfers_dir: Path | str | None = None,
    bridge_dir: Path | str | None = None,
) -> BridgeStorage:
    mode, storage = _resolve_storage(
        db_path=db_path,
        media_root=media_root,
        transfers_dir=transfers_dir,
        bridge_dir=bridge_dir,
    )
    if not isinstance(storage, BridgeStorage):
        raise ValueError(
            f"Text/image messages need the WhatsApp companion bridge (active storage mode: {mode}). "
            r"Run .\bin\wa-bridge.cmd once, link WhatsApp via QR, then retry."
        )
    return storage


def list_messages(
    person: str | None = None,
    timestamp: str | None = None,
    tolerance_minutes: int = 15,
    after: str | None = None,
    before: str | None = None,
    direction: str = "all",
    kinds: str | None = None,
    limit: int = 100,
    db_path: Path | str | None = None,
    media_root: Path | str | None = None,
    transfers_dir: Path | str | None = None,
    bridge_dir: Path | str | None = None,
) -> dict:
    """List text/image/voice messages (chronological) from the bridge store."""
    storage = _require_bridge_storage(db_path, media_root, transfers_dir, bridge_dir)

    after_dt = parse_user_timestamp(after) if after else None
    before_dt = parse_user_timestamp(before) if before else None
    if timestamp:
        target_dt = parse_user_timestamp(timestamp)
        tol = max(0, int(tolerance_minutes)) * 60
        after_dt = target_dt - timedelta(seconds=tol)
        before_dt = target_dt + timedelta(seconds=tol)

    kind_list = [k.strip() for k in (kinds or "").split(",") if k.strip()]
    msgs = storage.list_messages(
        person=person,
        after=after_dt,
        before=before_dt,
        direction=direction,
        kinds=kind_list or None,
        limit=limit,
    )
    return {
        "count": len(msgs),
        "messages": [m.to_dict() for m in msgs],
    }


def _resolve_single_message(
    storage: BridgeStorage,
    message_id: int | None,
    person: str | None,
    timestamp: str | None,
    tolerance_minutes: int,
    kinds: list[str],
) -> ChatMessage | None:
    if message_id is not None:
        return storage.get_message_by_id(int(message_id))
    after_dt = before_dt = None
    if timestamp:
        target_dt = parse_user_timestamp(timestamp)
        tol = max(0, int(tolerance_minutes)) * 60
        after_dt = target_dt - timedelta(seconds=tol)
        before_dt = target_dt + timedelta(seconds=tol)
    msgs = storage.list_messages(
        person=person,
        after=after_dt,
        before=before_dt,
        kinds=kinds,
        limit=1,
    )
    return msgs[-1] if msgs else None


def read_image_message(
    message_id: int | None = None,
    person: str | None = None,
    timestamp: str | None = None,
    tolerance_minutes: int = 15,
    prefer_vision: bool = False,
    db_path: Path | str | None = None,
    media_root: Path | str | None = None,
    transfers_dir: Path | str | None = None,
    bridge_dir: Path | str | None = None,
) -> dict:
    """Download a WhatsApp image and extract its text offline (Windows OCR)."""
    storage = _require_bridge_storage(db_path, media_root, transfers_dir, bridge_dir)
    msg = _resolve_single_message(
        storage,
        message_id,
        person,
        timestamp,
        tolerance_minutes,
        kinds=["image"],
    )
    if msg is None:
        return {"status": "not_found", "error": "No matching image message found."}
    if msg.kind != "image":
        return {
            "status": "not_an_image",
            "error": f"Message {msg.message_id} is a {msg.kind} message, not an image.",
            "message": msg.to_dict(),
        }

    msg = storage.ensure_media(msg)
    if not msg.downloaded or not msg.media_path:
        return {
            "status": "media_not_downloaded",
            "error": storage.last_download_error
            or "Start the companion bridge (wa-bridge) so it can download this image.",
            "message": msg.to_dict(),
        }

    result = extract_image_text_raw(Path(msg.media_path), prefer_vision=prefer_vision)
    return {
        "status": "ok" if result.get("error") is None else "error",
        "text": result.get("text", ""),
        "engine": result.get("engine"),
        "error": result.get("error"),
        "image_path": msg.media_path,
        "message": msg.to_dict(),
    }


def build_digest(
    person: str | None = None,
    after: str | None = None,
    before: str | None = None,
    direction: str = "all",
    limit: int = 200,
    goal: str | None = None,
    language: str | None = None,
    model: str | None = None,
    backend: str | None = None,
    use_cache: bool = True,
    max_voice: int = 40,
    max_images: int = 40,
    db_path: Path | str | None = None,
    media_root: Path | str | None = None,
    transfers_dir: Path | str | None = None,
    bridge_dir: Path | str | None = None,
) -> dict:
    """Compile a WhatsApp thread (text + voice transcripts + image OCR) into one prompt."""
    storage = _require_bridge_storage(db_path, media_root, transfers_dir, bridge_dir)
    after_dt = parse_user_timestamp(after) if after else None
    before_dt = parse_user_timestamp(before) if before else None

    msgs = storage.list_messages(
        person=person,
        after=after_dt,
        before=before_dt,
        direction=direction,
        limit=limit,
    )
    if not msgs:
        return {
            "status": "empty",
            "error": "No messages matched. Check the contact/group name and time window.",
            "digest": "",
        }

    cache = TranscriptCache()
    voice_done = 0
    images_done = 0
    rendered: list[dict] = []
    notes: list[str] = []

    for m in msgs:
        entry: dict = {
            "message_id": m.message_id,
            "timestamp": m.timestamp_local,
            "sender": m.sender_name or m.chat_name,
            "direction": m.direction,
            "kind": m.kind,
        }
        body = ""
        try:
            if m.kind == "text":
                body = m.text.strip()
                entry["text"] = body

            elif m.kind == "audio":
                if voice_done >= max_voice:
                    body = "[voice note - skipped: max_voice limit reached]"
                else:
                    voice_done += 1
                    m2 = storage.ensure_media(m)
                    if m2.downloaded and m2.media_path:
                        res = transcribe_audio(
                            audio_path=m2.media_path,
                            model=model,
                            language=language,
                            task="transcribe",
                            backend=backend,
                            cache=cache,
                            use_cache=use_cache,
                        )
                        body = res.text.strip()
                        entry["transcript"] = body
                        entry["engine"] = res.model
                    else:
                        body = (
                            "[voice note - could not download: "
                            + (storage.last_download_error or "bridge offline")
                            + "]"
                        )

            elif m.kind == "image":
                caption = (m.text or "").strip()
                entry["caption"] = caption
                if images_done >= max_images:
                    body = "[image - skipped: max_images limit reached]"
                else:
                    images_done += 1
                    m2 = storage.ensure_media(m)
                    if m2.downloaded and m2.media_path:
                        ocr_cache = Path(str(m2.media_path) + ".ocr.txt")
                        if ocr_cache.is_file():
                            ocr_text = ocr_cache.read_text(encoding="utf-8", errors="replace")
                            engine = "cache"
                        else:
                            ocr_res = extract_image_text_raw(Path(m2.media_path))
                            ocr_text = str(ocr_res.get("text") or "")
                            engine = ocr_res.get("engine")
                            if ocr_text:
                                try:
                                    ocr_cache.write_text(ocr_text, encoding="utf-8")
                                except Exception:
                                    pass
                            elif ocr_res.get("error"):
                                notes.append(str(ocr_res["error"]))
                        entry["image_path"] = m2.media_path
                        entry["image_text_engine"] = engine
                        if caption:
                            body = f"[caption] {caption}\n"
                        body += "[image text]\n" + (ocr_text.strip() or "(no readable text)")
                    else:
                        body = "[image - could not download: " + (
                            storage.last_download_error or "bridge offline"
                        ) + "]"

            elif m.kind in ("document", "video", "sticker"):
                label = m.filename or m.kind
                body = f"[{m.kind}] {label}"
                if m.text:
                    body += f"\ncaption: {m.text.strip()}"
                entry["text"] = body

            else:
                body = m.text.strip() or f"[{m.kind}]"

        except Exception as exc:  # keep the digest going even if one item fails
            body = f"[{m.kind} - failed: {exc}]"

        entry["body"] = body
        rendered.append(entry)

    header = [
        "# WhatsApp thread digest",
        "",
        f"- Chat / contact: {person or 'all chats'}",
        f"- Window: {after or 'start'} -> {before or 'now'}",
        f"- Messages: {len(rendered)} (voice transcribed: {voice_done}, images read: {images_done})",
        f"- Generated: {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z')}",
    ]
    if goal:
        header += ["", f"**Goal for the agent:** {goal}"]

    lines = list(header) + ["", "---", ""]
    for e in rendered:
        ts = e["timestamp"]
        who = e["sender"]
        kind = e["kind"]
        arrow = "outgoing" if e["direction"] == "outgoing" else "incoming"
        lines.append(f"### {ts} | {who} | {arrow} {kind}")
        lines.append("")
        lines.append(e.get("body") or "(empty)")
        lines.append("")

    if notes:
        lines += ["---", "", "**Notes**", ""]
        lines += [f"- {n}" for n in dict.fromkeys(notes)]

    return {
        "status": "ok",
        "count": len(rendered),
        "voice_transcribed": voice_done,
        "images_read": images_done,
        "digest": "\n".join(lines).strip() + "\n",
        "messages": rendered,
    }

def transcribe_all_audio(
    person: str,
    after: str | None = None,
    before: str | None = None,
    limit: int = 500,
    language: str | None = None,
    model: str | None = None,
    backend: str | None = None,
    task: str = "transcribe",
    use_cache: bool = True,
    newest_first: bool = True,
    db_path: Path | str | None = None,
    media_root: Path | str | None = None,
    transfers_dir: Path | str | None = None,
    bridge_dir: Path | str | None = None,
    progress=None,
) -> dict:
    """Download + transcribe every voice note in a chat/group (chronological output)."""
    storage = _require_bridge_storage(db_path, media_root, transfers_dir, bridge_dir)
    after_dt = parse_user_timestamp(after) if after else None
    before_dt = parse_user_timestamp(before) if before else None

    msgs = storage.list_messages(
        person=person,
        after=after_dt,
        before=before_dt,
        kinds=["audio"],
        limit=limit,
    )
    total = len(msgs)
    work = list(reversed(msgs)) if newest_first else list(msgs)
    cache = TranscriptCache()

    results: list[dict] = []
    failures: list[dict] = []
    for idx, m in enumerate(work, start=1):
        item = {
            "message_id": m.message_id,
            "timestamp": m.timestamp_local,
            "sender": m.sender_name or m.chat_name,
            "direction": m.direction,
            "duration_seconds": m.duration_seconds,
        }
        try:
            m2 = storage.ensure_media(m)
            if not (m2.downloaded and m2.media_path):
                item["error"] = storage.last_download_error or "media not available (expired on WhatsApp?)"
                failures.append(item)
            else:
                res = transcribe_audio(
                    audio_path=m2.media_path,
                    model=model,
                    language=language,
                    task=task,
                    backend=backend,
                    cache=cache,
                    use_cache=use_cache,
                )
                item["text"] = res.text.strip()
                item["language"] = res.language
                item["engine"] = res.model
                item["cached"] = res.cached
                results.append(item)
        except Exception as exc:
            item["error"] = str(exc)
            failures.append(item)

        if progress:
            try:
                progress(idx, total, item)
            except Exception:
                pass

    results.sort(key=lambda r: r["timestamp"])
    lines = [
        f"# Voice notes - {person}",
        "",
        f"- Window: {after or 'start'} -> {before or 'now'}",
        f"- Voice notes found: {total}",
        f"- Transcribed: {len(results)}",
        f"- Failed / unavailable: {len(failures)}",
        f"- Generated: {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z')}",
        "",
        "---",
        "",
    ]
    for r in results:
        dur = f" ({r['duration_seconds']}s)" if r.get("duration_seconds") else ""
        lines += [
            f"### {r['timestamp']} | {r['sender']}{dur}",
            "",
            r.get("text") or "(empty)",
            "",
        ]
    if failures:
        lines += ["---", "", "## Not transcribed", ""]
        for f in failures:
            lines.append(f"- {f['timestamp']} | {f['sender']} | {f.get('error')}")

    return {
        "status": "ok",
        "total": total,
        "transcribed": len(results),
        "failed": len(failures),
        "transcripts": results,
        "failures": failures,
        "markdown": "\n".join(lines).strip() + "\n",
    }
