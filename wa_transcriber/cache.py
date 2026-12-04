"""Local SQLite cache for transcribed WhatsApp voice notes."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


def default_cache_dir() -> Path:
    env_dir = os.environ.get("WA_TRANSCRIBER_CACHE_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "whatsapp-voice-transcriber" / "cache"
    return Path.home() / ".cache" / "whatsapp-voice-transcriber"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class CachedTranscript:
    audio_sha256: str
    model: str
    language: str
    task: str
    text: str
    detected_language: str | None
    segments: list[dict]
    engine: str
    created_at: str


class TranscriptCache:
    """Stores transcription results keyed by (audio_sha256, model, language, task)."""

    def __init__(self, cache_dir: Path | str | None = None) -> None:
        self.cache_dir = Path(cache_dir).expanduser() if cache_dir else default_cache_dir()
        self.db_path = self.cache_dir / "transcripts.db"

    def _connect(self) -> sqlite3.Connection:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS transcripts (
                audio_sha256 TEXT NOT NULL,
                model TEXT NOT NULL,
                language TEXT NOT NULL,
                task TEXT NOT NULL,
                text TEXT NOT NULL,
                detected_language TEXT,
                segments_json TEXT NOT NULL,
                engine TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (audio_sha256, model, language, task)
            )
            """
        )
        return conn

    def get(
        self,
        audio_sha256: str,
        model: str,
        language: str | None,
        task: str,
    ) -> CachedTranscript | None:
        lang_key = language or "auto"
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT audio_sha256, model, language, task, text, detected_language,
                       segments_json, engine, created_at
                FROM transcripts
                WHERE audio_sha256 = ? AND model = ? AND language = ? AND task = ?
                """,
                (audio_sha256, model, lang_key, task),
            ).fetchone()
        if row is None:
            return None
        return CachedTranscript(
            audio_sha256=row["audio_sha256"],
            model=row["model"],
            language=row["language"],
            task=row["task"],
            text=row["text"],
            detected_language=row["detected_language"],
            segments=json.loads(row["segments_json"]),
            engine=row["engine"],
            created_at=row["created_at"],
        )

    def put(
        self,
        audio_sha256: str,
        model: str,
        language: str | None,
        task: str,
        text: str,
        detected_language: str | None,
        segments: list[dict],
        engine: str,
    ) -> None:
        lang_key = language or "auto"
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO transcripts (
                    audio_sha256, model, language, task, text,
                    detected_language, segments_json, engine, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(audio_sha256, model, language, task) DO UPDATE SET
                    text = excluded.text,
                    detected_language = excluded.detected_language,
                    segments_json = excluded.segments_json,
                    engine = excluded.engine,
                    created_at = excluded.created_at
                """,
                (
                    audio_sha256,
                    model,
                    lang_key,
                    task,
                    text,
                    detected_language,
                    json.dumps(segments, ensure_ascii=False),
                    engine,
                    now_iso,
                ),
            )
            conn.commit()
