"""Shared orchestration layer used by both the CLI and MCP server."""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

from .bridge_storage import (
    BridgeNotConfiguredError,
    BridgeStorage,
    default_bridge_dir,
)
from .cache import TranscriptCache
from .timeparse import parse_user_timestamp
from .transcriber import (
    detect_available_backends,
    find_ffmpeg,
    transcribe_audio,
)
from .whatsapp_db import (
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
