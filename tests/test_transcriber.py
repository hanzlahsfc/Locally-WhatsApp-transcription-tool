"""Tests for silent ffmpeg decoding, TranscriptCache, and mock Whisper transcription."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

from wa_transcriber.cache import TranscriptCache
from wa_transcriber.transcriber import convert_to_wav_16k_mono, find_ffmpeg, transcribe_audio


def synthesize_test_audio(out_dir: Path, name: str = "sample") -> Path:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required for audio fixture synthesis")
    enc_proc = subprocess.run(
        [ffmpeg, "-encoders"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )
    if "libopus" in enc_proc.stdout:
        target = out_dir / f"{name}.opus"
        codec_args = ["-c:a", "libopus"]
    else:
        target = out_dir / f"{name}.m4a"
        codec_args = ["-c:a", "aac"]

    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.0",
            *codec_args,
            str(target),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    return target


class TranscriberTests(unittest.TestCase):
    def test_silent_ffmpeg_decode_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src_audio = synthesize_test_audio(tmp_path)
            wav_out = tmp_path / "decoded.wav"

            convert_to_wav_16k_mono(src_audio, wav_out)
            self.assertTrue(wav_out.is_file())
            with wave.open(str(wav_out), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getframerate(), 16000)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertGreater(wf.getnframes(), 14000)

            cache = TranscriptCache(cache_dir=tmp_path / "cache")
            res1 = transcribe_audio(
                src_audio,
                language="en",
                backend="mock",
                cache=cache,
                use_cache=True,
            )
            self.assertFalse(res1.cached)
            self.assertEqual(res1.engine, "mock")
            self.assertIn("[mock transcribe", res1.text)

            res2 = transcribe_audio(
                src_audio,
                language="en",
                backend="mock",
                cache=cache,
                use_cache=True,
            )
            self.assertTrue(res2.cached)
            self.assertEqual(res2.text, res1.text)
            self.assertEqual(res2.audio_sha256, res1.audio_sha256)


if __name__ == "__main__":
    unittest.main()
