"""Offline image text extraction for WhatsApp images/screenshots.

Primary path: Windows.Media.Ocr via `winsdk` (no network, no extra installs on
Windows 10/11 with the English OCR pack). Optional fallback: any OpenAI-compatible
vision endpoint configured through VISION_API_BASE / VISION_API_KEY / VISION_MODEL.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import urllib.request
from pathlib import Path

_OCR_LOCK = asyncio.Lock()


def _load_winsdk():
    try:
        from winsdk.windows.graphics.imaging import BitmapDecoder  # noqa: F401
        from winsdk.windows.media.ocr import OcrEngine  # noqa: F401
        from winsdk.windows.storage import FileAccessMode, StorageFile  # noqa: F401

        return True
    except Exception:
        return False


def ocr_engine_available() -> bool:
    if os.name != "nt":
        return False
    if not _load_winsdk():
        return False
    try:
        from winsdk.windows.media.ocr import OcrEngine

        return OcrEngine.try_create_from_user_profile_languages() is not None
    except Exception:
        return False


def _vision_endpoint() -> tuple[str, str, str] | None:
    base = os.environ.get("VISION_API_BASE")
    if not base:
        return None
    return (
        base.rstrip("/"),
        os.environ.get("VISION_API_KEY", ""),
        os.environ.get("VISION_MODEL", ""),
    )


async def _ocr_windows(image_path: Path) -> str:
    from winsdk.windows.graphics.imaging import BitmapDecoder
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.storage import FileAccessMode, StorageFile

    async with _OCR_LOCK:
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise RuntimeError(
                "Windows OCR engine unavailable. Add an OCR language pack in "
                "Windows Settings -> Time & language -> Language & region."
            )
        file = await StorageFile.get_file_from_path_async(str(image_path))
        stream = await file.open_async(FileAccessMode.READ)
        try:
            decoder = await BitmapDecoder.create_async(stream)
            bitmap = await decoder.get_software_bitmap_async()
            result = await engine.recognize_async(bitmap)
            lines = []
            for line in result.lines:
                text = " ".join(word.text for word in line.words).strip()
                if text:
                    lines.append(text)
            return "\n".join(lines).strip()
        finally:
            stream.close()


def _describe_with_vision_api(image_path: Path) -> str:
    endpoint = _vision_endpoint()
    if endpoint is None:
        raise RuntimeError("No vision API configured.")
    base, key, model = endpoint
    if not model:
        raise RuntimeError("VISION_MODEL is not set.")

    mime = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Describe this WhatsApp image precisely. If it is a screenshot, "
                            "transcribe all visible text verbatim first, then summarize what "
                            "the screen shows. If it is a photo/document, describe the content "
                            "and any text it contains. Answer in English."
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{encoded}"},
                    },
                ],
            }
        ],
        "max_tokens": 1200,
    }
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120.0) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str(data["choices"][0]["message"]["content"]).strip()


def extract_text(image_path: Path | str, prefer_vision: bool = False) -> dict:
    """Return {text, engine, error} for an image on disk."""
    path = Path(image_path)
    if not path.is_file():
        return {"text": "", "engine": None, "error": f"Image not found: {path}"}

    if prefer_vision and _vision_endpoint():
        try:
            return {
                "text": _describe_with_vision_api(path),
                "engine": "vision-api",
                "error": None,
            }
        except Exception as exc:
            return {"text": "", "engine": "vision-api", "error": str(exc)}

    if ocr_engine_available():
        try:
            return {
                "text": asyncio.run(_ocr_windows(path)),
                "engine": "windows-ocr",
                "error": None,
            }
        except Exception as exc:
            ocr_error = str(exc)
    else:
        ocr_error = (
            "Windows OCR unavailable (install the 'winsdk' package in this venv and an "
            "OCR language pack, or set VISION_API_BASE/VISION_MODEL for a vision endpoint)."
        )

    if _vision_endpoint():
        try:
            return {
                "text": _describe_with_vision_api(path),
                "engine": "vision-api",
                "error": None,
            }
        except Exception as exc:
            return {"text": "", "engine": "vision-api", "error": f"{ocr_error}; vision: {exc}"}

    return {"text": "", "engine": None, "error": ocr_error}
