"""Silent audio decoding (via ffmpeg) and offline Whisper transcription."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from .cache import TranscriptCache, sha256_file

_MLX_MODEL_ALIASES = {
    "tiny": "mlx-community/whisper-tiny",
    "base": "mlx-community/whisper-base",
    "small": "mlx-community/whisper-small",
    "medium": "mlx-community/whisper-medium",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
    "turbo": "mlx-community/whisper-large-v3-turbo",
    "large-v3-turbo-q4": "mlx-community/whisper-large-v3-turbo-q4",
    "turbo-q4": "mlx-community/whisper-large-v3-turbo-q4",
}

DEFAULT_MODELS = {
    "mlx-whisper": "mlx-community/whisper-large-v3-turbo-q4",
    "faster-whisper": "turbo",
    "openai-whisper": "turbo",
    "whisper-cpp": "ggml-large-v3-turbo.bin",
    "mock": "mock-whisper",
}


class TranscriberError(RuntimeError):
    """Base error during audio conversion or transcription."""


class FFmpegNotFoundError(TranscriberError):
    """Raised when ffmpeg is missing."""


class TranscriberNotInstalledError(TranscriberError):
    """Raised when no local Whisper backend is installed."""


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    language: str | None
    segments: list[dict]
    engine: str
    model: str
    cached: bool
    audio_sha256: str

    def to_dict(self) -> dict:
        return asdict(self)


def find_ffmpeg() -> str | None:
    """Locate ffmpeg executable without touching stdin/stdout."""
    candidates: list[str | None] = [
        shutil.which("ffmpeg"),
        "/opt/homebrew/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
    ]
    if os.name == "nt":
        candidates.append(r"C:\ffmpeg\bin\ffmpeg.exe")
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(str(Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"))
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    return None


def convert_to_wav_16k_mono(input_path: Path, output_path: Path) -> Path:
    """Decode an audio file directly to 16kHz mono PCM WAV with zero audio playback."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        install_hint = (
            "winget install Gyan.FFmpeg" if os.name == "nt" else "brew install ffmpeg"
        )
        raise FFmpegNotFoundError(
            f"ffmpeg not found. Install it with: {install_hint}"
        )
    if not input_path.is_file():
        raise TranscriberError(f"Audio file not found: '{input_path}'")

    cmd = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-loglevel",
        "error",
        "-i",
        str(input_path),
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(output_path),
    ]
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not output_path.is_file():
        err = (proc.stderr or "").strip() or f"exit code {proc.returncode}"
        raise TranscriberError(f"ffmpeg failed to decode '{input_path}': {err}")
    return output_path


def _find_whisper_cpp_bin() -> str | None:
    for name in ("whisper-cli", "whisper-cpp"):
        found = shutil.which(name)
        if found:
            return found
    return None


def detect_available_backends() -> list[str]:
    """Return installed local Whisper backends in priority order."""
    backends: list[str] = []
    if importlib.util.find_spec("mlx_whisper") is not None:
        backends.append("mlx-whisper")
    if importlib.util.find_spec("faster_whisper") is not None:
        backends.append("faster-whisper")
    if _find_whisper_cpp_bin() is not None:
        backends.append("whisper-cpp")
    if importlib.util.find_spec("whisper") is not None or shutil.which("whisper") is not None:
        backends.append("openai-whisper")
    return backends


def _resolve_backend_and_model(
    backend: str | None,
    model: str | None,
) -> tuple[str, str]:
    chosen_backend = backend or os.environ.get("WA_TRANSCRIBER_BACKEND") or ""
    if not chosen_backend:
        available = detect_available_backends()
        if not available:
            project_root = Path(__file__).resolve().parent.parent
            if os.name == "nt":
                setup_cmd = str(project_root / "setup.ps1")
                hint = f"Run '.\\setup.ps1' (at '{setup_cmd}') to install faster-whisper into a local virtualenv."
            else:
                setup_cmd = str(project_root / "setup.sh")
                hint = f"Run '{setup_cmd}' to install mlx-whisper (Apple Silicon) or faster-whisper into a local virtualenv."
            raise TranscriberNotInstalledError(
                f"No local Whisper transcription backend is installed.\n{hint}"
            )
        chosen_backend = available[0]

    chosen_model = model or os.environ.get("WA_TRANSCRIBER_MODEL") or DEFAULT_MODELS.get(chosen_backend, "base")
    if chosen_backend == "mlx-whisper" and chosen_model in _MLX_MODEL_ALIASES:
        chosen_model = _MLX_MODEL_ALIASES[chosen_model]
    return chosen_backend, chosen_model


def _normalize_segments(raw_segments: list[dict] | None) -> list[dict]:
    normalized: list[dict] = []
    for seg in raw_segments or []:
        normalized.append(
            {
                "start": round(float(seg.get("start", 0.0)), 3),
                "end": round(float(seg.get("end", 0.0)), 3),
                "text": str(seg.get("text", "")).strip(),
            }
        )
    return normalized


def _run_mlx_whisper(wav_path: Path, model: str, language: str | None, task: str) -> tuple[str, str | None, list[dict]]:
    import mlx_whisper  # type: ignore[import-not-found]

    kwargs: dict = {
        "path_or_hf_repo": model,
        "task": task,
        "verbose": None,
        "condition_on_previous_text": False,
    }
    if language:
        kwargs["language"] = language
    # Redirect stdout to stderr so HuggingFace/mlx progress never corrupts MCP stdio stdout.
    with contextlib.redirect_stdout(sys.stderr):
        result = mlx_whisper.transcribe(str(wav_path), **kwargs)
    text = str(result.get("text", "")).strip()
    detected_lang = result.get("language")
    segments = _normalize_segments(result.get("segments"))
    return text, detected_lang, segments


_FASTER_WHISPER_CACHE: dict[str, object] = {}
_AV_PATCHED = False


def _patch_av_compat() -> None:
    """PyAV >= 16 removed the `metadata_errors` kwarg faster-whisper still passes."""
    global _AV_PATCHED
    if _AV_PATCHED:
        return
    try:
        import av  # type: ignore[import-not-found]

        original_open = av.open

        def compat_open(*args, **kwargs):
            kwargs.pop("metadata_errors", None)
            return original_open(*args, **kwargs)

        av.open = compat_open  # type: ignore[assignment]
    except Exception:
        pass
    _AV_PATCHED = True


def _get_faster_whisper_model(model: str):
    _patch_av_compat()
    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

    cached = _FASTER_WHISPER_CACHE.get(model)
    if cached is not None:
        return cached

    # CPU inference is dramatically faster with int8 than the float32 default.
    try:
        import ctranslate2  # type: ignore[import-not-found]

        has_cuda = ctranslate2.get_cuda_device_count() > 0
    except Exception:
        has_cuda = False
    device = "cuda" if has_cuda else "cpu"
    compute_type = "float16" if has_cuda else "int8"
    try:
        fw_model = WhisperModel(model, device=device, compute_type=compute_type)
    except Exception:
        fw_model = WhisperModel(model, device="auto", compute_type="default")
    _FASTER_WHISPER_CACHE[model] = fw_model
    return fw_model


def _text_quality(text: str) -> float:
    """Rough score: real words score high, byte-level garbage scores low."""
    if not text:
        return -1.0
    letters = sum(1 for ch in text if ch.isalpha())
    ctrl = sum(1 for ch in text if ord(ch) < 32 and ch not in "\n\r\t")
    bad = ctrl * 3 + text.count("\ufffd")
    return (letters / (len(text) + 1.0)) - (bad / (len(text) + 1.0))


def _run_faster_whisper(wav_path: Path, model: str, language: str | None, task: str) -> tuple[str, str | None, list[dict]]:
    with contextlib.redirect_stdout(sys.stderr):
        fw_model = _get_faster_whisper_model(model)
        beam_size = max(1, int(os.environ.get("WA_WHISPER_BEAM", "1") or 1))
        use_vad = os.environ.get("WA_WHISPER_VAD", "1") != "0"

        def _once(lang: str | None):
            seg_iter, info = fw_model.transcribe(
                str(wav_path),
                language=lang,
                task=task,
                beam_size=beam_size,
                vad_filter=use_vad,
                condition_on_previous_text=False,
            )
            segments: list[dict] = []
            texts: list[str] = []
            for s in seg_iter:
                t = s.text.strip()
                if t:
                    texts.append(t)
                segments.append(
                    {"start": round(float(s.start), 3), "end": round(float(s.end), 3), "text": t}
                )
            return " ".join(texts).strip(), getattr(info, "language", None), segments

        text, detected, segments = _once(language)
        # Short Urdu/Hinglish notes sometimes auto-detect into a byte-level
        # garbage stream; retry with explicit candidates and keep the best.
        if language is None and _text_quality(text) < 0.55:
            best = (_text_quality(text), text, detected, segments)
            for candidate in ("ur", "en", "hi"):
                ctext, cdetected, csegments = _once(candidate)
                score = _text_quality(ctext)
                if score > best[0]:
                    best = (score, ctext, cdetected, csegments)
                if score > 0.65:
                    break
            _, text, detected, segments = best

    return text, detected, segments


def _run_openai_whisper(wav_path: Path, model: str, language: str | None, task: str) -> tuple[str, str | None, list[dict]]:
    if importlib.util.find_spec("whisper") is not None:
        import whisper  # type: ignore[import-not-found]

        with contextlib.redirect_stdout(sys.stderr):
            w_model = whisper.load_model(model)
            result = w_model.transcribe(str(wav_path), language=language, task=task, verbose=False)
        return (
            str(result.get("text", "")).strip(),
            result.get("language"),
            _normalize_segments(result.get("segments")),
        )

    whisper_bin = shutil.which("whisper")
    if not whisper_bin:
        raise TranscriberNotInstalledError("openai-whisper CLI/package not found.")
    with tempfile.TemporaryDirectory(prefix="wa_ow_") as outdir:
        cmd = [
            whisper_bin,
            str(wav_path),
            "--model",
            model,
            "--task",
            task,
            "--output_format",
            "json",
            "--output_dir",
            outdir,
        ]
        if language:
            cmd.extend(["--language", language])
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise TranscriberError(f"whisper CLI failed: {proc.stderr.strip()}")
        json_file = Path(outdir) / f"{wav_path.stem}.json"
        data = json.loads(json_file.read_text(encoding="utf-8"))
        return (
            str(data.get("text", "")).strip(),
            data.get("language"),
            _normalize_segments(data.get("segments")),
        )


def _run_whisper_cpp(wav_path: Path, model: str, language: str | None, task: str) -> tuple[str, str | None, list[dict]]:
    bin_path = _find_whisper_cpp_bin()
    if not bin_path:
        raise TranscriberNotInstalledError("whisper-cli / whisper-cpp binary not found.")
    model_path = os.environ.get("WHISPER_CPP_MODEL") or model
    if not Path(model_path).is_file():
        raise TranscriberError(
            f"whisper-cpp model file not found at '{model_path}'. "
            "Set WHISPER_CPP_MODEL=/path/to/ggml-model.bin or pass --model."
        )
    with tempfile.TemporaryDirectory(prefix="wa_wcpp_") as outdir:
        out_prefix = Path(outdir) / "result"
        cmd = [
            bin_path,
            "-m",
            model_path,
            "-f",
            str(wav_path),
            "-oj",
            "-of",
            str(out_prefix),
        ]
        if language:
            cmd.extend(["-l", language])
        if task == "translate":
            cmd.append("--translate")
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise TranscriberError(f"whisper-cpp failed: {proc.stderr.strip()}")
        json_file = Path(f"{out_prefix}.json")
        if json_file.is_file():
            data = json.loads(json_file.read_text(encoding="utf-8"))
            segs = [
                {
                    "start": 0.0,
                    "end": 0.0,
                    "text": str(item.get("text", "")).strip(),
                }
                for item in data.get("transcription", [])
            ]
            text = " ".join(s["text"] for s in segs if s["text"]).strip()
            return text, language, segs
        return proc.stdout.strip(), language, []


def _run_mock(wav_path: Path, model: str, language: str | None, task: str) -> tuple[str, str | None, list[dict]]:
    import wave

    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        duration = round(frames / float(rate), 2) if rate else 0.0
    lang = language or "en"
    text = f"[mock {task} ({lang}, {duration:.2f}s)] {wav_path.name}"
    return text, lang, [{"start": 0.0, "end": duration, "text": text}]


def transcribe_audio(
    audio_path: Path | str,
    model: str | None = None,
    language: str | None = None,
    task: str = "transcribe",
    backend: str | None = None,
    cache: TranscriptCache | None = None,
    use_cache: bool = True,
) -> TranscriptionResult:
    """
    Transcribe a local WhatsApp audio file silently (zero playback) using local Whisper.
    """
    if task not in ("transcribe", "translate"):
        raise ValueError("task must be 'transcribe' or 'translate'")

    src = Path(audio_path).expanduser()
    if not src.is_file():
        raise TranscriberError(f"Audio file not found: '{src}'")

    chosen_backend, chosen_model = _resolve_backend_and_model(backend, model)
    audio_hash = sha256_file(src)
    cache_store = cache if cache is not None else TranscriptCache()

    if use_cache:
        hit = cache_store.get(audio_hash, chosen_model, language, task)
        # Ignore cached byte-level garbage from earlier auto-detect failures.
        if hit is not None and _text_quality(hit.text) >= 0.55:
            return TranscriptionResult(
                text=hit.text,
                language=hit.detected_language,
                segments=hit.segments,
                engine=hit.engine,
                model=hit.model,
                cached=True,
                audio_sha256=audio_hash,
            )

    with tempfile.TemporaryDirectory(prefix="wa_wav_") as tmpdir:
        wav_path = Path(tmpdir) / f"{src.stem}.wav"
        convert_to_wav_16k_mono(src, wav_path)

        runners = {
            "mlx-whisper": _run_mlx_whisper,
            "faster-whisper": _run_faster_whisper,
            "openai-whisper": _run_openai_whisper,
            "whisper-cpp": _run_whisper_cpp,
            "mock": _run_mock,
        }
        runner = runners.get(chosen_backend)
        if runner is None:
            raise TranscriberError(f"Unsupported transcription backend: '{chosen_backend}'")
        text, detected_lang, segments = runner(wav_path, chosen_model, language, task)

    if use_cache:
        cache_store.put(
            audio_sha256=audio_hash,
            model=chosen_model,
            language=language,
            task=task,
            text=text,
            detected_language=detected_lang,
            segments=segments,
            engine=chosen_backend,
        )

    return TranscriptionResult(
        text=text,
        language=detected_lang,
        segments=segments,
        engine=chosen_backend,
        model=chosen_model,
        cached=False,
        audio_sha256=audio_hash,
    )
