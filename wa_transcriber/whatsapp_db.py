"""Read-only reader for WhatsApp Desktop for Mac's ChatStorage.sqlite database."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

from .timeparse import core_data_to_datetime, datetime_to_core_data

DEFAULT_CONTAINER_DIR = (
    Path.home() / "Library" / "Group Containers" / "group.net.whatsapp.WhatsApp.shared"
)
AUDIO_EXTENSIONS = (".opus", ".ogg", ".m4a", ".aac", ".mp3", ".wav")


class WhatsAppError(RuntimeError):
    """Base error for WhatsApp storage reading."""


class WhatsAppDatabaseNotFoundError(WhatsAppError):
    """Raised when ChatStorage.sqlite cannot be found."""


class WhatsAppAccessError(WhatsAppError):
    """Raised when macOS denies read access to WhatsApp storage."""


@dataclass(frozen=True)
class ChatSummary:
    chat_id: int
    jid: str
    name: str
    last_message_local: str | None
    voice_message_count: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class VoiceMessage:
    message_id: int
    chat_id: int
    chat_name: str
    chat_jid: str
    sender_name: str | None
    sender_jid: str | None
    direction: str
    timestamp_unix: float
    timestamp_local: str
    timestamp_iso: str
    duration_seconds: int | None
    file_size: int | None
    media_local_path: str | None
    resolved_audio_path: str | None
    downloaded: bool

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ChatMessage:
    message_id: int
    wa_id: str
    chat_id: int
    chat_name: str
    chat_jid: str
    sender_name: str | None
    sender_jid: str | None
    direction: str
    timestamp_unix: float
    timestamp_local: str
    timestamp_iso: str
    kind: str
    text: str
    filename: str | None
    mimetype: str | None
    duration_seconds: int | None
    file_size: int | None
    media_path: str | None
    downloaded: bool

    def to_dict(self) -> dict:
        return asdict(self)


def default_db_path() -> Path:
    env_path = os.environ.get("WHATSAPP_DB_PATH")
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_CONTAINER_DIR / "ChatStorage.sqlite"


def default_media_root(db_path: Path) -> Path:
    env_root = os.environ.get("WHATSAPP_MEDIA_ROOT")
    if env_root:
        return Path(env_root).expanduser()
    return db_path.parent


def _digits_only(text: str) -> str:
    return re.sub(r"\D+", "", text)


def _format_local_human(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S %Z").strip()


class WhatsAppStorage:
    """Safe read-only accessor for WhatsApp Desktop's ChatStorage.sqlite and audio files."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        media_root: Path | str | None = None,
    ) -> None:
        self.db_path = Path(db_path).expanduser() if db_path else default_db_path()
        self.media_root = (
            Path(media_root).expanduser() if media_root else default_media_root(self.db_path)
        )

    def _validate_readable(self) -> None:
        try:
            exists = self.db_path.exists()
        except PermissionError as exc:
            raise WhatsAppAccessError(self._fda_message(exc)) from exc

        if not exists:
            # Also check if parent directory itself is unreadable (macOS TCC can raise or hide).
            parent = self.db_path.parent
            try:
                list(parent.iterdir()) if parent.exists() else None
            except PermissionError as exc:
                raise WhatsAppAccessError(self._fda_message(exc)) from exc
            raise WhatsAppDatabaseNotFoundError(
                f"WhatsApp database not found at '{self.db_path}'. "
                "Make sure WhatsApp Desktop for Mac is installed and has been opened at least once, "
                "or pass --db /path/to/ChatStorage.sqlite."
            )

        if not os.access(self.db_path, os.R_OK):
            raise WhatsAppAccessError(self._fda_message("Read permission denied"))

    def _fda_message(self, detail: object) -> str:
        return (
            f"macOS blocked read access to '{self.db_path}' ({detail}).\n"
            "To fix this, grant Full Disk Access to the app running this tool "
            "(e.g., Terminal, iTerm2, Antigravity, Claude, or Cursor):\n"
            "  System Settings -> Privacy & Security -> Full Disk Access -> enable your app, "
            "then restart that app."
        )

    @contextmanager
    def _connect_readonly(self) -> Iterator[sqlite3.Connection]:
        self._validate_readable()
        uri = f"file:{self.db_path.resolve()}?mode=ro"
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=2.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON;")
            # Probe schema to catch WAL/readonly lock errors early.
            conn.execute("SELECT name FROM sqlite_master LIMIT 1;").fetchall()
            yield conn
            return
        except PermissionError as exc:
            if conn is not None:
                conn.close()
            raise WhatsAppAccessError(self._fda_message(exc)) from exc
        except sqlite3.OperationalError as exc:
            if conn is not None:
                conn.close()
                conn = None
            msg = str(exc).lower()
            if "not authorized" in msg or "permission" in msg or "unable to open" in msg:
                # Could be Full Disk Access or WAL sidecar lock; try snapshot copy if readable.
                if not os.access(self.db_path, os.R_OK):
                    raise WhatsAppAccessError(self._fda_message(exc)) from exc
            # Fallback: copy DB + WAL/SHM to temporary directory so live WhatsApp locks never block us.
            with tempfile.TemporaryDirectory(prefix="wa_db_snap_") as tmpdir:
                snap_db = Path(tmpdir) / self.db_path.name
                try:
                    shutil.copy2(self.db_path, snap_db)
                    for suffix in ("-wal", "-shm"):
                        sidecar = Path(f"{self.db_path}{suffix}")
                        if sidecar.exists():
                            shutil.copy2(sidecar, Path(f"{snap_db}{suffix}"))
                except PermissionError as copy_exc:
                    raise WhatsAppAccessError(self._fda_message(copy_exc)) from copy_exc
                snap_conn = sqlite3.connect(f"file:{snap_db}?mode=ro", uri=True)
                snap_conn.row_factory = sqlite3.Row
                snap_conn.execute("PRAGMA query_only = ON;")
                try:
                    yield snap_conn
                finally:
                    snap_conn.close()
            return
        finally:
            if conn is not None:
                conn.close()

    def _inspect_schema(self, conn: sqlite3.Connection) -> dict[str, set[str]]:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
        cols: dict[str, set[str]] = {}
        for tbl in ("ZWACHATSESSION", "ZWAMESSAGE", "ZWAMEDIAITEM", "ZWAGROUPMEMBER", "ZWAPROFILEPUSHNAME"):
            if tbl in tables:
                info = conn.execute(f"PRAGMA table_info({tbl})").fetchall()
                cols[tbl] = {r["name"] for r in info}
            else:
                cols[tbl] = set()
        return cols

    def resolve_media_path(self, media_local_path: str | None) -> tuple[Path | None, bool]:
        """Resolve a ZWAMEDIAITEM.ZMEDIALOCALPATH value to an existing file on disk if downloaded."""
        if not media_local_path:
            return None, False
        raw = media_local_path.strip()
        if not raw:
            return None, False

        rel = raw.lstrip("/")
        p = Path(raw)
        candidates: list[Path] = []
        if p.is_absolute():
            candidates.append(p)
        candidates.extend(
            [
                self.media_root / "Message" / rel,
                self.media_root / rel,
                self.db_path.parent / "Message" / rel,
                self.db_path.parent / rel,
            ]
        )
        seen: set[Path] = set()
        for cand in candidates:
            if cand in seen:
                continue
            seen.add(cand)
            try:
                if cand.is_file():
                    return cand, True
            except PermissionError:
                continue
        # Return best expected path even if not yet downloaded.
        return candidates[0] if candidates else None, False

    def _voice_filter_sql(self, m_cols: set[str], mi_cols: set[str]) -> str:
        ext_checks = " OR ".join(f"LOWER(COALESCE(mi.ZMEDIALOCALPATH, '')) LIKE '%{ext}'" for ext in AUDIO_EXTENSIONS)
        if "ZMEDIAITEM" in m_cols and "ZMEDIALOCALPATH" in mi_cols:
            return f"(m.ZMESSAGETYPE = 3 OR ({ext_checks}))"
        return "m.ZMESSAGETYPE = 3"

    def list_chats(self, query: str | None = None, limit: int = 25) -> list[ChatSummary]:
        with self._connect_readonly() as conn:
            schema = self._inspect_schema(conn)
            c_cols = schema.get("ZWACHATSESSION", set())
            m_cols = schema.get("ZWAMESSAGE", set())
            mi_cols = schema.get("ZWAMEDIAITEM", set())
            if not c_cols or not m_cols:
                raise WhatsAppError("Unexpected ChatStorage.sqlite schema: missing ZWACHATSESSION or ZWAMESSAGE.")

            last_date_expr = "c.ZLASTMESSAGEDATE" if "ZLASTMESSAGEDATE" in c_cols else "MAX(m.ZMESSAGEDATE)"
            partner_expr = "COALESCE(c.ZPARTNERNAME, c.ZCONTACTJID, '')" if "ZPARTNERNAME" in c_cols else "COALESCE(c.ZCONTACTJID, '')"
            jid_expr = "COALESCE(c.ZCONTACTJID, '')" if "ZCONTACTJID" in c_cols else "''"
            voice_cond = self._voice_filter_sql(m_cols, mi_cols)
            join_mi = "LEFT JOIN ZWAMEDIAITEM mi ON m.ZMEDIAITEM = mi.Z_PK" if ("ZMEDIAITEM" in m_cols and mi_cols) else ""

            sql = f"""
                SELECT
                    c.Z_PK AS chat_id,
                    {jid_expr} AS jid,
                    {partner_expr} AS name,
                    {last_date_expr} AS last_ts,
                    SUM(CASE WHEN {voice_cond} THEN 1 ELSE 0 END) AS voice_count
                FROM ZWACHATSESSION c
                LEFT JOIN ZWAMESSAGE m ON m.ZCHATSESSION = c.Z_PK
                {join_mi}
                GROUP BY c.Z_PK
                ORDER BY COALESCE(last_ts, -9999999999) DESC
            """
            rows = conn.execute(sql).fetchall()

        q_lower = query.strip().lower() if query else None
        q_digits = _digits_only(query) if query else ""
        results: list[ChatSummary] = []
        for row in rows:
            name = str(row["name"] or "")
            jid = str(row["jid"] or "")
            if q_lower:
                matched = q_lower in name.lower() or q_lower in jid.lower()
                if not matched and len(q_digits) >= 3:
                    matched = q_digits in _digits_only(jid)
                if not matched:
                    continue
            last_local: str | None = None
            if row["last_ts"] is not None:
                last_local = _format_local_human(core_data_to_datetime(float(row["last_ts"])))
            results.append(
                ChatSummary(
                    chat_id=int(row["chat_id"]),
                    jid=jid,
                    name=name or jid,
                    last_message_local=last_local,
                    voice_message_count=int(row["voice_count"] or 0),
                )
            )
            if len(results) >= limit:
                break
        return results

    def _build_voice_query(self, schema: dict[str, set[str]]) -> tuple[str, bool]:
        c_cols = schema["ZWACHATSESSION"]
        m_cols = schema["ZWAMESSAGE"]
        mi_cols = schema["ZWAMEDIAITEM"]
        gm_cols = schema["ZWAGROUPMEMBER"]
        pn_cols = schema["ZWAPROFILEPUSHNAME"]

        has_mi = bool(mi_cols) and "ZMEDIAITEM" in m_cols
        has_gm = bool(gm_cols) and "ZGROUPMEMBER" in m_cols and "ZMEMBERJID" in gm_cols
        has_pn = bool(pn_cols) and "ZJID" in pn_cols and "ZPUSHNAME" in pn_cols

        partner_expr = "COALESCE(c.ZPARTNERNAME, c.ZCONTACTJID, '')" if "ZPARTNERNAME" in c_cols else "COALESCE(c.ZCONTACTJID, '')"
        jid_expr = "COALESCE(c.ZCONTACTJID, '')" if "ZCONTACTJID" in c_cols else "''"
        from_jid_expr = "m.ZFROMJID" if "ZFROMJID" in m_cols else "NULL"
        gm_jid_expr = "gm.ZMEMBERJID" if has_gm else "NULL"
        gm_name_expr = "gm.ZCONTACTNAME" if (has_gm and "ZCONTACTNAME" in gm_cols) else "NULL"
        pn_name_expr = "pn.ZPUSHNAME" if has_pn else "NULL"
        push_name_expr = "m.ZPUSHNAME" if "ZPUSHNAME" in m_cols else "NULL"

        duration_expr = "mi.ZMOVIEDURATION" if (has_mi and "ZMOVIEDURATION" in mi_cols) else "NULL"
        file_size_expr = "mi.ZFILESIZE" if (has_mi and "ZFILESIZE" in mi_cols) else "NULL"
        local_path_expr = "mi.ZMEDIALOCALPATH" if (has_mi and "ZMEDIALOCALPATH" in mi_cols) else "NULL"

        joins = ["JOIN ZWACHATSESSION c ON m.ZCHATSESSION = c.Z_PK"]
        if has_mi:
            joins.append("LEFT JOIN ZWAMEDIAITEM mi ON m.ZMEDIAITEM = mi.Z_PK")
        if has_gm:
            joins.append("LEFT JOIN ZWAGROUPMEMBER gm ON m.ZGROUPMEMBER = gm.Z_PK")
        if has_pn:
            sender_join_key = (
                f"COALESCE({gm_jid_expr}, {from_jid_expr}, c.ZCONTACTJID)"
                if (has_gm or "ZFROMJID" in m_cols)
                else "c.ZCONTACTJID"
            )
            joins.append(f"LEFT JOIN ZWAPROFILEPUSHNAME pn ON pn.ZJID = {sender_join_key}")

        voice_cond = self._voice_filter_sql(m_cols, mi_cols)
        sql = f"""
            SELECT
                m.Z_PK AS message_id,
                c.Z_PK AS chat_id,
                {partner_expr} AS chat_name,
                {jid_expr} AS chat_jid,
                COALESCE({gm_jid_expr}, {from_jid_expr}, CASE WHEN m.ZISFROMME = 0 THEN {jid_expr} ELSE NULL END) AS sender_jid,
                COALESCE({gm_name_expr}, {pn_name_expr}, {push_name_expr}) AS sender_name,
                m.ZISFROMME AS is_from_me,
                m.ZMESSAGEDATE AS raw_date,
                {duration_expr} AS duration_seconds,
                {file_size_expr} AS file_size,
                {local_path_expr} AS media_local_path
            FROM ZWAMESSAGE m
            {' '.join(joins)}
            WHERE {voice_cond}
        """
        return sql, has_mi

    def _row_to_voice_message(self, row: sqlite3.Row) -> VoiceMessage:
        dt = core_data_to_datetime(float(row["raw_date"] or 0.0))
        is_from_me = int(row["is_from_me"] or 0) == 1
        direction = "outgoing" if is_from_me else "incoming"
        chat_name = str(row["chat_name"] or row["chat_jid"] or "")
        chat_jid = str(row["chat_jid"] or "")
        sender_jid = str(row["sender_jid"]) if row["sender_jid"] else None
        sender_name = str(row["sender_name"]) if row["sender_name"] else None
        if is_from_me:
            sender_name = "Me"
        elif not sender_name and "@g.us" not in chat_jid:
            sender_name = chat_name or sender_jid

        media_local_path = str(row["media_local_path"]) if row["media_local_path"] else None
        resolved_path, exists = self.resolve_media_path(media_local_path)
        duration = int(row["duration_seconds"]) if row["duration_seconds"] is not None else None
        file_size = int(row["file_size"]) if row["file_size"] is not None else None

        return VoiceMessage(
            message_id=int(row["message_id"]),
            chat_id=int(row["chat_id"]),
            chat_name=chat_name,
            chat_jid=chat_jid,
            sender_name=sender_name,
            sender_jid=sender_jid,
            direction=direction,
            timestamp_unix=dt.timestamp(),
            timestamp_local=_format_local_human(dt),
            timestamp_iso=dt.isoformat(),
            duration_seconds=duration,
            file_size=file_size,
            media_local_path=media_local_path,
            resolved_audio_path=str(resolved_path) if (resolved_path and exists) else None,
            downloaded=exists,
        )

    @staticmethod
    def _matches_person(msg: VoiceMessage, person: str) -> bool:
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
        with self._connect_readonly() as conn:
            schema = self._inspect_schema(conn)
            base_sql, _ = self._build_voice_query(schema)
            row = conn.execute(f"{base_sql} AND m.Z_PK = ?", (int(message_id),)).fetchone()
        return self._row_to_voice_message(row) if row is not None else None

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
        """
        Find voice messages matching optional person, direction, and time constraints.

        Returns `(matches, nearest_fallback)`. When `target_time` is provided, `matches` contains
        messages within `+/- tolerance_minutes` sorted by closeness to `target_time`; if none fall
        within the window, `nearest_fallback` contains up to 5 closest messages for that person/direction.
        """
        if direction not in ("all", "incoming", "outgoing"):
            raise ValueError("direction must be 'all', 'incoming', or 'outgoing'")

        with self._connect_readonly() as conn:
            schema = self._inspect_schema(conn)
            base_sql, _ = self._build_voice_query(schema)
            clauses: list[str] = []
            params: list[object] = []

            if direction == "incoming":
                clauses.append("m.ZISFROMME = 0")
            elif direction == "outgoing":
                clauses.append("m.ZISFROMME = 1")

            if after is not None:
                clauses.append("m.ZMESSAGEDATE >= ?")
                params.append(datetime_to_core_data(after))
            if before is not None:
                clauses.append("m.ZMESSAGEDATE <= ?")
                params.append(datetime_to_core_data(before))

            where_extra = (" AND " + " AND ".join(clauses)) if clauses else ""
            order_sql = "ORDER BY m.ZMESSAGEDATE DESC"
            rows = conn.execute(f"{base_sql}{where_extra} {order_sql}", params).fetchall()

        all_msgs = [self._row_to_voice_message(r) for r in rows]
        if person:
            all_msgs = [m for m in all_msgs if self._matches_person(m, person)]

        if target_time is None:
            return all_msgs[:limit], []

        target_unix = target_time.timestamp()
        tol_seconds = max(0, int(tolerance_minutes)) * 60
        in_window = [m for m in all_msgs if abs(m.timestamp_unix - target_unix) <= tol_seconds]
        in_window.sort(key=lambda m: abs(m.timestamp_unix - target_unix))

        if in_window:
            return in_window[:limit], []

        # Nearest fallback across all matching person/direction messages (even outside after/before if needed).
        nearest = sorted(all_msgs, key=lambda m: abs(m.timestamp_unix - target_unix))[: min(5, limit)]
        return [], nearest
