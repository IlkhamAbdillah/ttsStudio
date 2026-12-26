"""WAV validation, assembly and conversion.

Audio is always handled as decoded PCM frames. Files are never joined by
appending bytes, and any change of rate or channels is explicit.
"""

from __future__ import annotations

import io
import shutil
import struct
import subprocess
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import soundfile

from .errors import InvalidAudio, StudioError, ToolMissing

_ENCODINGS = {1: "pcm_u8", 2: "pcm_s16le", 3: "pcm_s24le", 4: "pcm_s32le"}
FFMPEG_TIMEOUT = 300


@dataclass(frozen=True)
class AudioInfo:
    sample_rate: int
    channels: int
    encoding: str
    frames: int
    duration_seconds: float
    file_size_bytes: int

    def format(self) -> dict[str, Any]:
        return {
            "container": "wav",
            "encoding": self.encoding,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
        }

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _read(data: bytes) -> tuple[AudioInfo, bytes]:
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise InvalidAudio("The audio is not a valid WAV file (missing RIFF/WAVE header).")
    declared = struct.unpack("<I", data[4:8])[0]
    if declared + 8 > len(data):
        raise InvalidAudio(
            "The WAV file is truncated.", details={"declared_bytes": declared + 8, "actual_bytes": len(data)}
        )
    try:
        with wave.open(io.BytesIO(data)) as reader:
            rate, channels, width = reader.getframerate(), reader.getnchannels(), reader.getsampwidth()
            frames = reader.getnframes()
            pcm = reader.readframes(frames)
        with soundfile.SoundFile(io.BytesIO(data)) as second:
            agrees = (second.samplerate, second.channels, second.frames) == (rate, channels, frames)
    except (wave.Error, EOFError, soundfile.LibsndfileError, ZeroDivisionError) as exc:
        raise InvalidAudio(f"The WAV file could not be decoded: {exc}") from exc
    if frames == 0 or rate == 0:
        raise InvalidAudio("The WAV file contains no audio frames.")
    if len(pcm) != frames * channels * width or not agrees:
        raise InvalidAudio("The WAV header does not match its audio data.")
    if pcm.count(0) == len(pcm):
        raise InvalidAudio("The audio is completely silent.")
    info = AudioInfo(
        rate, channels, _ENCODINGS.get(width, f"pcm_{width * 8}"), frames, round(frames / rate, 6), len(data)
    )
    return info, pcm


def inspect_wav_bytes(data: bytes) -> AudioInfo:
    return _read(data)[0]


def inspect_wav(path: Path) -> AudioInfo:
    try:
        return inspect_wav_bytes(path.read_bytes())
    except FileNotFoundError:
        raise InvalidAudio(f"The audio file is missing: {path.name}") from None


def wrap_pcm16(pcm: bytes, sample_rate: int, channels: int) -> bytes:
    """Add a WAV header to raw 16-bit little-endian PCM without altering samples."""
    if not pcm or len(pcm) % (2 * channels):
        raise InvalidAudio("The provider returned an incomplete raw PCM stream.")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(2)
        writer.setframerate(sample_rate)
        writer.writeframes(pcm)
    return buffer.getvalue()


def concatenate(parts: list[bytes], gap_ms: int = 0) -> bytes:
    """Join WAV files with identical formats at the frame level, with optional silence between."""
    decoded = [_read(part) for part in parts]
    if not decoded:
        raise InvalidAudio("There is no audio to join.")
    first = decoded[0][0]
    key = (first.sample_rate, first.channels, first.encoding)
    for info, _ in decoded[1:]:
        if (info.sample_rate, info.channels, info.encoding) != key:
            raise InvalidAudio(
                "The dialogue turns have different audio formats and were not joined.",
                details={"formats": [i.format() for i, _ in decoded]},
            )
    if first.encoding != "pcm_s16le":
        raise InvalidAudio(f"Joining {first.encoding} audio is not supported.")
    silence = b"\0" * (int(first.sample_rate * gap_ms / 1000) * first.channels * 2)
    return wrap_pcm16(silence.join(pcm for _, pcm in decoded), first.sample_rate, first.channels)


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def _ffmpeg(args: list[str]) -> None:
    binary = ffmpeg_path()
    if binary is None:
        raise ToolMissing(
            "FFmpeg is not installed or not on PATH.",
            hint="Install FFmpeg (see docs/INSTALLATION.md). It is only needed for MP3 export and format conversion.",
        )
    command = [
        binary,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-y",
        *args,
    ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=FFMPEG_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        raise StudioError("FFmpeg timed out.", code="conversion_failed") from None
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()[-400:]
        raise StudioError(f"FFmpeg failed: {detail or result.returncode}", code="conversion_failed")


def convert_wav(source: Path, target: Path, sample_rate: int, channels: int) -> AudioInfo:
    _ffmpeg(["-i", str(source), "-ar", str(sample_rate), "-ac", str(channels), "-c:a", "pcm_s16le",
             "-bitexact", "-f", "wav", str(target)])  # fmt: skip
    info = inspect_wav(target)
    if (info.sample_rate, info.channels) != (sample_rate, channels):
        raise InvalidAudio("The converted audio does not have the requested format.")
    return info


def export_mp3(source: Path, target: Path, bitrate_kbps: int = 192) -> dict[str, Any]:
    _ffmpeg(["-i", str(source), "-c:a", "libmp3lame", "-b:a", f"{bitrate_kbps}k", "-f", "mp3", str(target)])
    try:
        info = soundfile.info(str(target))
    except soundfile.LibsndfileError as exc:
        raise InvalidAudio(f"The exported MP3 could not be read back: {exc}") from exc
    if not info.frames:
        raise InvalidAudio("The exported MP3 is empty.")
    return {
        "container": "mp3",
        "encoding": "mp3",
        "sample_rate": info.samplerate,
        "channels": info.channels,
        "duration_seconds": round(info.duration, 6),
        "file_size_bytes": target.stat().st_size,
    }
