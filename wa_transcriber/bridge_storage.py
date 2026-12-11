"""Read-only Python adapter for the local WhatsApp Web companion bridge (wa_bridge)."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
import zlib
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from .whatsapp_db import ChatMessage, ChatSummary, VoiceMessage, WhatsAppError


class BridgeNotConfiguredError(WhatsAppError):
    """Raised when the local WhatsApp companion bridge has not been paired yet."""


def default_bridge_dir() -> Path:
    env_dir = os.environ.get("WHATSAPP_BRIDGE_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
        return base / "whatsapp-voice-transcriber" / "bridge"
    return Path.home() / ".cache" / "whatsapp-voice-transcriber" / "bridge"


def default_bridge_url() -> str:
    env_url = os.environ.get("WHATSAPP_BRIDGE_URL")
    if env_url:
        return env_url.rstrip("/")
    port = os.environ.get("WHATSAPP_BRIDGE_PORT", "8765")
    return f"http://127.0.0.1:{port}"


def _local_tz():
    return datetime.now().astimezone().tzinfo


def _digits_only(text: str) -> str:
    return re.sub(r"\D+", "", text)


def _deterministic_id(key: str) -> int:
    val = zlib.crc32(key.encode("utf-8")) & 0x7FFFFFFF
    return val if val != 0 else 1


def _format_local_human(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S %Z").strip()


class BridgeStorage:
    """
    Storage adapter reading `store.json` written by `wa_bridge/index.mjs` and
    calling the bridge's localhost HTTP API to silently download voice notes on demand.
    """

    def __init__(
        self,
        bridge_dir: Path | str | None = None,
        bridge_url: str | None = None,
    ) -> None:
        self.bridge_dir = Path(bridge_dir).expanduser() if bridge_dir else default_bridge_dir()
        self.store_path = self.bridge_dir / "store.json"
        self.bridge_url = bridge_url.rstrip("/") if bridge_url else default_bridge_url()
        self.last_download_error: str | None = None

    def _pair_instructions(self) -> str:
        cmd = r".\bin\wa-bridge.cmd" if os.name == "nt" else "./bin/wa-bridge"
        return (
            f"WhatsApp companion bridge store not found at '{self.store_path}'.\n"
            f"Run '{cmd}' once in a terminal and scan the QR code in WhatsApp -> Linked Devices "
            "to sync your chats, groups, and voice messages."
        )

    def _load_store(self) -> dict:
        if not self.store_path.is_file():
            raise BridgeNotConfiguredError(self._pair_instructions())
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise WhatsAppError(f"Failed to read bridge store '{self.store_path}': {exc}") from exc
        if not isinstance(data, dict):
            raise WhatsAppError(f"Invalid bridge store format in '{self.store_path}'.")
        return data

    def check_bridge_health(self) -> dict | None:
        url = f"{self.bridge_url}/health"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

    def _build_voice_messages(self, store: dict) -> tuple[list[VoiceMessage], dict[int, str]]:
        chats = store.get("chats") or {}
        contacts = store.get("contacts") or {}
        raw_voices = store.get("voice_messages") or {}
        tz = _local_tz()

        messages: list[VoiceMessage] = []
        wa_id_map: dict[int, str] = {}

        for wa_id, rec in raw_voices.items():
            if not isinstance(rec, dict):
                continue
            chat_jid = str(rec.get("chat_jid") or "")
            chat_info = chats.get(chat_jid) or {}
            chat_name = str(
                chat_info.get("name")
                or (contacts.get(chat_jid) or {}).get("name")
                or chat_jid
            )

            is_from_me = bool(rec.get("is_from_me"))
            direction = "outgoing" if is_from_me else "incoming"
            sender_jid = str(rec["sender_jid"]) if rec.get("sender_jid") else None
            sender_name = str(rec["sender_name"]) if rec.get("sender_name") else None
            if not sender_name and sender_jid:
                sender_name = (contacts.get(sender_jid) or {}).get("name")
            if is_from_me:
                sender_name = "Me"
            elif not sender_name and "@g.us" not in chat_jid:
                sender_name = chat_name or sender_jid

            ts_unix = float(rec.get("timestamp_unix") or 0.0)
            dt = datetime.fromtimestamp(ts_unix, tz=timezone.utc).astimezone(tz)

            audio_path_raw = rec.get("audio_path")
            resolved_path: Path | None = None
            downloaded = False
            if audio_path_raw:
                cand = Path(str(audio_path_raw))
                if not cand.is_absolute():
                    cand = self.bridge_dir / cand
                if cand.is_file():
                    resolved_path = cand
                    downloaded = True

            msg_id = _deterministic_id(str(wa_id))
            wa_id_map[msg_id] = str(wa_id)

            duration = rec.get("duration_seconds")
            messages.append(
                VoiceMessage(
                    message_id=msg_id,
                    chat_id=_deterministic_id(f"chat:{chat_jid}"),
                    chat_name=chat_name,
                    chat_jid=chat_jid,
                    sender_name=sender_name,
                    sender_jid=sender_jid,
                    direction=direction,
                    timestamp_unix=ts_unix,
                    timestamp_local=_format_local_human(dt),
                    timestamp_iso=dt.isoformat(),
                    duration_seconds=int(duration) if duration is not None else None,
                    file_size=resolved_path.stat().st_size if resolved_path else None,
                    media_local_path=str(audio_path_raw) if audio_path_raw else None,
                    resolved_audio_path=str(resolved_path) if resolved_path else None,
                    downloaded=downloaded,
                )
            )

        messages.sort(key=lambda m: m.timestamp_unix, reverse=True)
        return messages, wa_id_map

    def list_chats(self, query: str | None = None, limit: int = 25) -> list[ChatSummary]:
        store = self._load_store()
        chats = store.get("chats") or {}
        contacts = store.get("contacts") or {}
        voices, _ = self._build_voice_messages(store)
        tz = _local_tz()

        voice_counts: dict[str, int] = {}
        latest_voice_ts: dict[str, float] = {}
        for v in voices:
            voice_counts[v.chat_jid] = voice_counts.get(v.chat_jid, 0) + 1
            if v.timestamp_unix > latest_voice_ts.get(v.chat_jid, 0.0):
                latest_voice_ts[v.chat_jid] = v.timestamp_unix

        all_jids = set(chats.keys()) | set(voice_counts.keys())
        rows: list[tuple[float, ChatSummary]] = []
        for jid in all_jids:
            c = chats.get(jid) or {}
            name = str(c.get("name") or (contacts.get(jid) or {}).get("name") or jid)
            last_ts = max(float(c.get("last_ts") or 0.0), latest_voice_ts.get(jid, 0.0))
            last_local = (
                _format_local_human(datetime.fromtimestamp(last_ts, tz=timezone.utc).astimezone(tz))
                if last_ts > 0
                else None
            )
            rows.append(
                (
                    last_ts,
                    ChatSummary(
                        chat_id=_deterministic_id(f"chat:{jid}"),
                        jid=jid,
                        name=name,
                        last_message_local=last_local,
                        voice_message_count=voice_counts.get(jid, 0),
                    ),
                )
            )

        rows.sort(key=lambda item: item[0], reverse=True)
        q_lower = query.strip().lower() if query else None
        q_digits = _digits_only(query) if query else ""

        results: list[ChatSummary] = []
        for _, summary in rows:
            if q_lower:
                matched = q_lower in summary.name.lower() or q_lower in summary.jid.lower()
                if not matched and len(q_digits) >= 3:
                    matched = q_digits in _digits_only(summary.jid)
                if not matched:
                    continue
            results.append(summary)
            if len(results) >= limit:
                break
        return results

    def _build_messages(self, store: dict) -> list[ChatMessage]:
        chats = store.get("chats") or {}
        contacts = store.get("contacts") or {}
        raw_messages = dict(store.get("messages") or {})
        for wa_id, vrec in (store.get("voice_messages") or {}).items():
            if wa_id not in raw_messages and isinstance(vrec, dict):
                raw_messages[wa_id] = {
                    **vrec,
                    "kind": "audio",
                    "text": "",
                    "media_path": vrec.get("audio_path"),
                }
        tz = _local_tz()
        messages: list[ChatMessage] = []

        for wa_id, rec in raw_messages.items():
            if not isinstance(rec, dict):
                continue
            chat_jid = str(rec.get("chat_jid") or "")
            chat_info = chats.get(chat_jid) or {}
            chat_name = str(
                chat_info.get("name")
                or (contacts.get(chat_jid) or {}).get("name")
                or chat_jid
            )

            is_from_me = bool(rec.get("is_from_me"))
            direction = "outgoing" if is_from_me else "incoming"
            sender_jid = str(rec["sender_jid"]) if rec.get("sender_jid") else None
            sender_name = str(rec["sender_name"]) if rec.get("sender_name") else None
            if not sender_name and sender_jid:
                sender_name = (contacts.get(sender_jid) or {}).get("name")
            if is_from_me:
                sender_name = "Me"
            elif not sender_name and "@g.us" not in chat_jid:
                sender_name = chat_name or sender_jid

            ts_unix = float(rec.get("timestamp_unix") or 0.0)
            dt = datetime.fromtimestamp(ts_unix, tz=timezone.utc).astimezone(tz)

            media_raw = rec.get("media_path") or rec.get("audio_path")
            resolved: Path | None = None
            if media_raw:
                cand = Path(str(media_raw))
                if not cand.is_absolute():
                    cand = self.bridge_dir / cand
                if cand.is_file():
                    resolved = cand

            duration = rec.get("duration_seconds")
            messages.append(
                ChatMessage(
                    message_id=_deterministic_id(str(wa_id)),
                    wa_id=str(wa_id),
                    chat_id=_deterministic_id(f"chat:{chat_jid}"),
                    chat_name=chat_name,
                    chat_jid=chat_jid,
                    sender_name=sender_name,
                    sender_jid=sender_jid,
                    direction=direction,
                    timestamp_unix=ts_unix,
                    timestamp_local=_format_local_human(dt),
                    timestamp_iso=dt.isoformat(),
                    kind=str(rec.get("kind") or "text"),
                    text=str(rec.get("text") or ""),
                    filename=rec.get("file_name") or None,
                    mimetype=rec.get("mimetype") or None,
                    duration_seconds=int(duration) if duration is not None else None,
                    file_size=resolved.stat().st_size if resolved else None,
                    media_path=str(resolved) if resolved else (str(media_raw) if media_raw else None),
                    downloaded=bool(resolved),
                )
            )

        messages.sort(key=lambda m: m.timestamp_unix)
        return messages

    def list_messages(
        self,
        person: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
        direction: str = "all",
        kinds: list[str] | None = None,
        limit: int | None = None,
    ) -> list[ChatMessage]:
        if direction not in ("all", "incoming", "outgoing"):
            raise ValueError("direction must be 'all', 'incoming', or 'outgoing'")

        store = self._load_store()
        messages = self._build_messages(store)
        after_ts = after.timestamp() if after is not None else None
        before_ts = before.timestamp() if before is not None else None
        wanted = {k.strip().lower() for k in (kinds or []) if k and k.strip()}

        filtered: list[ChatMessage] = []
        for m in messages:
            if direction != "all" and m.direction != direction:
                continue
            if after_ts is not None and m.timestamp_unix < after_ts:
                continue
            if before_ts is not None and m.timestamp_unix > before_ts:
                continue
            if wanted and m.kind.lower() not in wanted:
                continue
            if person and not self._matches_person(m, person):
                continue
            filtered.append(m)

        if limit is not None and limit > 0 and len(filtered) > limit:
            filtered = filtered[-limit:]
        return filtered

    def get_message_by_id(self, message_id: int) -> ChatMessage | None:
        store = self._load_store()
        target = int(message_id)
        for m in self._build_messages(store):
            if m.message_id == target:
                return m
        return None

    def ensure_media(self, message: ChatMessage) -> ChatMessage:
        """Ask the running bridge to silently download the media for this message."""
        self.last_download_error = None
        if message.downloaded and message.media_path and Path(message.media_path).is_file():
            return message

        payload = json.dumps({"wa_id": message.wa_id}).encode("utf-8")
        for endpoint in ("/download-media", "/download"):
            req = urllib.request.Request(
                f"{self.bridge_url}{endpoint}",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=60.0) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except urllib.error.URLError as exc:
                cmd = r".\bin\wa-bridge.cmd" if os.name == "nt" else "./bin/wa-bridge"
                self.last_download_error = (
                    f"Bridge HTTP API at {self.bridge_url} is unreachable ({exc}). "
                    f"Start the companion bridge with '{cmd}' so it can download this media."
                )
                return message
            except Exception as exc:
                self.last_download_error = f"Bridge download request failed: {exc}"
                return message

            if not isinstance(data, dict) or not data.get("ok"):
                self.last_download_error = str(
                    (data or {}).get("error") or "Unknown bridge download error."
                )
                # Try the next endpoint only if the route was missing.
                if isinstance(data, dict) and "Not found" not in str(data.get("error", "")):
                    return message
                continue

            media_path_str = data.get("media_path") or data.get("audio_path")
            if not media_path_str:
                self.last_download_error = "Bridge did not return a media path."
                return message
            resolved = Path(str(media_path_str))
            if not resolved.is_absolute():
                resolved = self.bridge_dir / resolved
            if not resolved.is_file():
                self.last_download_error = (
                    f"Bridge reported '{resolved}' but the file does not exist on disk."
                )
                return message

            return replace(
                message,
                media_path=str(resolved),
                file_size=resolved.stat().st_size,
                downloaded=True,
            )
        return message

    @staticmethod
    def _matches_person(msg: ChatMessage | VoiceMessage, person: str) -> bool:
        q = person.strip().lower()
        if not q:
            return True
        fields = [msg.chat_name, msg.chat_jid, msg.sender_name or "", msg.sender_jid or ""]
        if any(q in f.lower() for f in fields):
            return True
        q_digits = _digits_only(q)
        if len(q_digits) >= 3:
            if any(q_digits in _digits_only(f) for f in (msg.chat_jid, msg.sender_jid or "")):
                return True
        return False

    def get_voice_message_by_id(self, message_id: int) -> VoiceMessage | None:
        store = self._load_store()
        voices, _ = self._build_voice_messages(store)
        target = int(message_id)
        for v in voices:
            if v.message_id == target:
                return v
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

        store = self._load_store()
        voices, _ = self._build_voice_messages(store)
        after_ts = after.timestamp() if after is not None else None
        before_ts = before.timestamp() if before is not None else None

        filtered: list[VoiceMessage] = []
        for v in voices:
            if direction != "all" and v.direction != direction:
                continue
            if after_ts is not None and v.timestamp_unix < after_ts:
                continue
            if before_ts is not None and v.timestamp_unix > before_ts:
                continue
            if person and not self._matches_person(v, person):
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

    def ensure_downloaded(self, message: VoiceMessage) -> VoiceMessage:
        """Ask the running companion bridge to silently download/decrypt a voice note if not yet on disk."""
        self.last_download_error = None
        if message.downloaded and message.resolved_audio_path and Path(message.resolved_audio_path).is_file():
            return message

        store = self._load_store()
        _, wa_id_map = self._build_voice_messages(store)
        wa_id = wa_id_map.get(message.message_id)
        if not wa_id:
            self.last_download_error = "Could not map message_id back to a bridge WhatsApp message ID."
            return message

        payload = json.dumps({"wa_id": wa_id}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.bridge_url}/download",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            cmd = r".\bin\wa-bridge.cmd" if os.name == "nt" else "./bin/wa-bridge"
            self.last_download_error = (
                f"Bridge HTTP API at {self.bridge_url} is unreachable ({exc}). "
                f"Start the companion bridge with '{cmd}' so it can download this voice note."
            )
            return message
        except Exception as exc:
            self.last_download_error = f"Bridge download request failed: {exc}"
            return message

        audio_path_str = data.get("audio_path") if isinstance(data, dict) else None
        if not data.get("ok") or not audio_path_str:
            self.last_download_error = str((data or {}).get("error") or "Unknown bridge download error.")
            return message

        resolved = Path(str(audio_path_str))
        if not resolved.is_absolute():
            resolved = self.bridge_dir / resolved
        if not resolved.is_file():
            self.last_download_error = f"Bridge reported '{resolved}' but the file does not exist on disk."
            return message

        return replace(
            message,
            resolved_audio_path=str(resolved),
            file_size=resolved.stat().st_size,
            downloaded=True,
        )
