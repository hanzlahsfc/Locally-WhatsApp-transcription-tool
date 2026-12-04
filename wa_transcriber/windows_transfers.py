"""Read-only reader for Windows WhatsApp Desktop's unencrypted shared\\transfers audio folder."""

from __future__ import annotations

import os
import re
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .whatsapp_db import AUDIO_EXTENSIONS, ChatSummary, VoiceMessage, WhatsAppError

_WA_AUDIO_NAME_RE = re.compile(
    r"WhatsApp\s+(?:Audio|Ptt)\s+(\d{4})-(\d{2})-(\d{2})\s+at\s+(\d{1,2})\.(\d{2})\.(\d{2})(?:\s*([AP]M))?",
    re.IGNORECASE,
)
_WA_SHORT_NAME_RE = re.compile(
    r"(?:AUD|PTT)-(\d{4})(\d{2})(\d{2})-WA\d+",
    re.IGNORECASE,
)


class WindowsTransfersNotFoundError(WhatsAppError):
    """Raised when the Windows WhatsApp shared\\transfers directory cannot be found."""


def find_default_windows_transfers_dir() -> Path | None:
    """Locate %LOCALAPPDATA%\\Packages\\5319275A.WhatsAppDesktop_*\\LocalState\\shared\\transfers."""
    env_dir = os.environ.get("WHATSAPP_TRANSFERS_DIR")
    if env_dir:
        return Path(env_dir).expanduser()

    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
    packages_dir = base / "Packages"
    if not packages_dir.is_dir():
        return None

    candidates = sorted(packages_dir.glob("5319275A.WhatsAppDesktop_*"))
    for pkg in candidates:
        transfers = pkg / "LocalState" / "shared" / "transfers"
        if transfers.is_dir():
            return transfers
    if candidates:
        return candidates[0] / "LocalState" / "shared" / "transfers"
    return None


def _local_tz():
    return datetime.now().astimezone().tzinfo


def _deterministic_id(key: str) -> int:
    val = zlib.crc32(key.replace("\\", "/").encode("utf-8")) & 0x7FFFFFFF
    return val if val != 0 else 1


def _extract_audio_timestamp(path: Path, mtime: float) -> datetime:
    """Infer timestamp from WhatsApp filename patterns, falling back to file mtime."""
    tz = _local_tz()
    mtime_dt = datetime.fromtimestamp(mtime, tz=tz)
    name = path.name

    m_full = _WA_AUDIO_NAME_RE.search(name)
    if m_full:
        year, month, day = int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3))
        hour, minute, second = int(m_full.group(4)), int(m_full.group(5)), int(m_full.group(6))
        ampm = (m_full.group(7) or "").upper()
        if ampm == "PM" and hour < 12:
            hour += 12
        elif ampm == "AM" and hour == 12:
            hour = 0
        try:
            return datetime(year, month, day, hour, minute, second, tzinfo=tz)
        except ValueError:
            pass

    m_short = _WA_SHORT_NAME_RE.search(name)
    if m_short:
        year, month, day = int(m_short.group(1)), int(m_short.group(2)), int(m_short.group(3))
        try:
            if mtime_dt.date() == datetime(year, month, day, tzinfo=tz).date():
                return mtime_dt
            return datetime(
                year,
                month,
                day,
                mtime_dt.hour,
                mtime_dt.minute,
                mtime_dt.second,
                tzinfo=tz,
            )
        except ValueError:
            pass

    return mtime_dt


@dataclass(frozen=True)
class _ScannedAudio:
    voice: VoiceMessage
    folder_name: str
    file_name: str


class WindowsTransfersStorage:
    """
    Read-only storage backend for Windows WhatsApp Desktop.

    Scans `%LOCALAPPDATA%\\Packages\\5319275A.WhatsAppDesktop_*\\LocalState\\shared\\transfers`
    (or a custom directory) for unencrypted `.opus`/`.ogg`/`.m4a` audio files.
    """

    def __init__(self, transfers_dir: Path | str | None = None) -> None:
        resolved = (
            Path(transfers_dir).expanduser()
            if transfers_dir
            else find_default_windows_transfers_dir()
        )
        self.transfers_dir = resolved

    def _validate_dir(self) -> Path:
        if self.transfers_dir is None or not self.transfers_dir.exists():
            expected = (
                str(self.transfers_dir)
                if self.transfers_dir
                else r"%LOCALAPPDATA%\Packages\5319275A.WhatsAppDesktop_*\LocalState\shared\transfers"
            )
            raise WindowsTransfersNotFoundError(
                f"Windows WhatsApp transfers directory not found at '{expected}'. "
                "Make sure WhatsApp Desktop (Microsoft Store) is installed and audio messages have downloaded "
                "(Settings -> Storage -> Auto-download -> Audio), or pass --transfers-dir / set WHATSAPP_TRANSFERS_DIR."
            )
        if not self.transfers_dir.is_dir():
            raise WindowsTransfersNotFoundError(
                f"Transfers path is not a directory: '{self.transfers_dir}'"
            )
        return self.transfers_dir

    def _scan_audio_files(self) -> list[_ScannedAudio]:
        root = self._validate_dir()
        items: list[_ScannedAudio] = []
        for dirpath, _, filenames in os.walk(root):
            dp = Path(dirpath)
            for fname in filenames:
                if not fname.lower().endswith(AUDIO_EXTENSIONS):
                    continue
                fpath = dp / fname
                try:
                    st = fpath.stat()
                except OSError:
                    continue
                rel = fpath.relative_to(root)
                rel_posix = rel.as_posix()
                folder_name = rel.parent.name if rel.parent != Path(".") else "WhatsApp Transfers"
                dt = _extract_audio_timestamp(fpath, st.st_mtime)
                ts_local = dt.strftime("%Y-%m-%d %H:%M:%S %Z").strip()
                msg = VoiceMessage(
                    message_id=_deterministic_id(rel_posix),
                    chat_id=_deterministic_id(f"folder:{folder_name}"),
                    chat_name=folder_name,
                    chat_jid=f"windows-transfers:{rel.parent.as_posix()}",
                    sender_name=folder_name,
                    sender_jid=None,
                    direction="incoming",
                    timestamp_unix=dt.timestamp(),
                    timestamp_local=ts_local,
                    timestamp_iso=dt.isoformat(),
                    duration_seconds=None,
                    file_size=st.st_size,
                    media_local_path=rel_posix,
                    resolved_audio_path=str(fpath),
                    downloaded=True,
                )
                items.append(
                    _ScannedAudio(
                        voice=msg,
                        folder_name=folder_name,
                        file_name=fname,
                    )
                )
        items.sort(key=lambda x: x.voice.timestamp_unix, reverse=True)
        return items

    def list_chats(self, query: str | None = None, limit: int = 25) -> list[ChatSummary]:
        scanned = self._scan_audio_files()
        grouped: dict[str, dict] = {}
        for entry in scanned:
            v = entry.voice
            bucket = grouped.get(entry.folder_name)
            if bucket is None:
                grouped[entry.folder_name] = {
                    "chat_id": v.chat_id,
                    "jid": v.chat_jid,
                    "name": entry.folder_name,
                    "last_ts": v.timestamp_unix,
                    "last_local": v.timestamp_local,
                    "count": 1,
                }
            else:
                bucket["count"] += 1
                if v.timestamp_unix > bucket["last_ts"]:
                    bucket["last_ts"] = v.timestamp_unix
                    bucket["last_local"] = v.timestamp_local

        ordered = sorted(grouped.values(), key=lambda b: b["last_ts"], reverse=True)
        q_lower = query.strip().lower() if query else None
        results: list[ChatSummary] = []
        for b in ordered:
            if q_lower and q_lower not in b["name"].lower() and q_lower not in b["jid"].lower():
                continue
            results.append(
                ChatSummary(
                    chat_id=b["chat_id"],
                    jid=b["jid"],
                    name=b["name"],
                    last_message_local=b["last_local"],
                    voice_message_count=b["count"],
                )
            )
            if len(results) >= limit:
                break
        return results

    def get_voice_message_by_id(self, message_id: int) -> VoiceMessage | None:
        target = int(message_id)
        for entry in self._scan_audio_files():
            if entry.voice.message_id == target:
                return entry.voice
        return None

    def find_voice_messages(
        self,
        person: str | None = None,
        target_time: datetime | None = None,
        tolerance_minutes: int = 15,
        after: datetime | None = None,
        before: datetime | None = None,
        direction: str = "all",
        limit: int = 20,
    ) -> tuple[list[VoiceMessage], list[VoiceMessage]]:
        if direction not in ("all", "incoming", "outgoing"):
            raise ValueError("direction must be 'all', 'incoming', or 'outgoing'")

        if direction == "outgoing":
            # Windows transfers cache does not store incoming/outgoing flags.
            return [], []

        scanned = self._scan_audio_files()
        after_ts = after.timestamp() if after is not None else None
        before_ts = before.timestamp() if before is not None else None
        q = person.strip().lower() if person else None

        filtered: list[VoiceMessage] = []
        for entry in scanned:
            v = entry.voice
            if after_ts is not None and v.timestamp_unix < after_ts:
                continue
            if before_ts is not None and v.timestamp_unix > before_ts:
                continue
            if q:
                haystack = f"{entry.folder_name} {entry.file_name} {v.media_local_path or ''}".lower()
                if q not in haystack:
                    continue
            filtered.append(v)

        if target_time is None:
            return filtered[:limit], []

        target_unix = target_time.timestamp()
        tol_seconds = max(0, int(tolerance_minutes)) * 60
        in_window = [m for m in filtered if abs(m.timestamp_unix - target_unix) <= tol_seconds]
        in_window.sort(key=lambda m: abs(m.timestamp_unix - target_unix))
        if in_window:
            return in_window[:limit], []

        nearest = sorted(filtered, key=lambda m: abs(m.timestamp_unix - target_unix))[: min(5, limit)]
        return [], nearest
