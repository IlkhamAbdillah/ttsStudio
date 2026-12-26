"""A local stand-in for the Gemini API, used by tests only.

It speaks HTTP, so the real google-genai SDK and the real provider adapter are
exercised without network access or quota. The audio is a plain sine tone.

    python backend/tests/fake_google.py 9100   # used by the Playwright suite
"""

from __future__ import annotations

import base64
import io
import json
import math
import re
import struct
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

GOOD_KEY = "test-key-0123456789-abcdefghij"
MODELS = {"gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"}
VOICES = [
    {"id": "Kore", "display_name": "Kore", "type": "prebuilt", "gender": "female", "language_code": "en-US", "description": "Firm"},
    {"id": "Charon", "display_name": "Charon", "type": "prebuilt", "gender": "male", "language_code": "en-US", "description": "Informative"},
    {"id": "Achird", "display_name": "Achird", "type": "prebuilt", "gender": "male", "language_code": "en-US", "description": "Friendly"},
    {"id": "Puck", "display_name": "Puck", "type": "prebuilt", "gender": "male", "language_code": "en-US", "description": "Upbeat"},
    {"id": "Bayu", "display_name": "Bayu", "type": "prebuilt", "gender": "male", "language_code": "id-ID", "description": "Test-only voice"},
]  # fmt: skip


def tone(seconds: float = 0.5, rate: int = 24000, channels: int = 1, frequency: float = 220.0) -> bytes:
    frames = bytearray()
    for n in range(int(seconds * rate)):
        frames += struct.pack("<h", int(9000 * math.sin(2 * math.pi * frequency * n / rate))) * channels
    return bytes(frames)


def speech_like(pcm: bytes, rate: int = 24000) -> bytes:
    """Give a tone the uneven loudness of speech, so demo waveforms look plausible."""
    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm)
    shaped = []
    for n, sample in enumerate(samples):
        t = n / rate
        syllables = abs(math.sin(math.pi * 3.7 * t)) * (
            0.55 + 0.45 * math.sin(2.3 * t + 1) * math.sin(7.1 * t)
        )
        shaped.append(int(sample * max(0.03, syllables)))
    return struct.pack(f"<{len(shaped)}h", *shaped)


def wav(pcm: bytes, rate: int = 24000, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()


class FakeGoogle:
    def __init__(self, port: int = 0) -> None:
        self.requests: list[dict] = []
        self.bodies: list[dict] = []
        self.custom: dict[str, dict] = {}
        self.failures: list[tuple[int, str, dict]] = []  # consumed by the next generations, in order
        self.fail_text: dict[str, tuple[int, str]] = {}  # text fragment -> permanent failure
        self.audio: dict | None = None  # override the audio block of the response
        self.status = "completed"
        self.delay = 0.0
        self.voices_status = 200
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:
                pass

            def _send(self, status: int, payload: dict, headers: dict | None = None) -> None:
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            def _fail(self, status: int, message: str, headers: dict | None = None) -> None:
                self._send(
                    status, {"error": {"code": status, "message": message, "status": "ERROR"}}, headers
                )

            def _handle(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                url = urlparse(self.path)
                with fake.lock:
                    fake.requests.append(
                        {"method": self.command, "path": url.path, "query": parse_qs(url.query)}
                    )
                cloud = "/projects/" in url.path
                if not cloud and self.headers.get("x-goog-api-key") != GOOD_KEY:
                    return self._fail(400, "API key not valid. Please pass a valid API key.")
                if not cloud and not url.path.startswith("/v1beta/"):
                    return self._fail(404, "not found: TTS needs v1beta")
                if match := re.search(r"/models/([\w.-]+):generateContent$", url.path):
                    return fake.generate_content(self, match[1], body)
                if match := re.search(r"/models/([\w.-]+)$", url.path):
                    if match[1] not in MODELS:
                        return self._fail(404, f"models/{match[1]} is not found")
                    return self._send(200, {"name": f"models/{match[1]}", "displayName": match[1]})
                if url.path.endswith("/voices"):
                    if fake.voices_status != 200:
                        return self._fail(fake.voices_status, "voices are not enabled for this project")
                    if self.command == "POST":
                        voice_id = f"voice_test{len(fake.custom) + 1}"
                        voice = {**body["voice"], "id": voice_id}
                        fake.custom[voice_id] = voice
                        sample = {"mime_type": "audio/wav", "data": base64.b64encode(wav(tone())).decode()}
                        fake.bodies.append(body)
                        return self._send(200, {**voice, "sample_audio": sample})
                    return self._send(200, {"voices": [*fake.custom.values(), *VOICES]})
                if match := re.search(r"/voices/(\w+)$", url.path):
                    if match[1] not in fake.custom:
                        return self._fail(404, "voice not found")
                    del fake.custom[match[1]]
                    return self._send(200, {})
                if url.path.endswith("/interactions"):
                    return fake.interaction(self, body)
                return self._fail(404, f"no such path {url.path}")

            do_GET = do_POST = do_DELETE = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def start(self) -> FakeGoogle:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def generations(self) -> int:
        return sum(r["path"].endswith(("/interactions", ":generateContent")) for r in self.requests)

    def _gate(self, handler, text: str) -> bool:
        """Apply configured failures. Returns True when the request was answered with one."""
        time.sleep(self.delay)
        for fragment, (status, message) in list(self.fail_text.items()):
            if fragment in text:
                handler._fail(status, message)
                return True
        with self.lock:
            failure = self.failures.pop(0) if self.failures else None
        if failure:
            handler._fail(*failure)
        return bool(failure)

    def interaction(self, handler, body: dict) -> None:
        self.bodies.append(body)
        content = body["input"][0]["content"]
        text = " ".join(c["text"] for c in content)
        if self._gate(handler, text):
            return
        if body["model"] not in MODELS:
            return handler._fail(404, f"model {body['model']} not found")
        data = wav(speech_like(tone(min(9.0, 0.3 + len(text) / 15), frequency=180 + len(text) % 9 * 20)))
        audio = {"type": "audio", "mime_type": "audio/wav", "data": base64.b64encode(data).decode()}
        output = [audio | self.audio] if self.audio is not None else [audio]
        if self.audio == {}:
            output = [{"type": "text", "text": "I cannot say that."}]
        tokens = len(text) // 4 + 1
        handler._send(
            200,
            {
                "id": "int_1",
                "status": self.status,
                "model": body["model"],
                "created": "2026-12-26T00:00:00Z",
                "updated": "2026-12-26T00:00:01Z",
                "steps": [{"type": "model_output", "content": output}],
                "usage": {
                    "total_input_tokens": tokens,
                    "total_output_tokens": 50,
                    "total_tokens": tokens + 50,
                },
            },
        )

    def generate_content(self, handler, model: str, body: dict) -> None:
        self.bodies.append(body)
        if self._gate(handler, json.dumps(body)):
            return
        data = base64.b64encode(wav(tone())).decode()
        handler._send(
            200,
            {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [{"inlineData": {"mimeType": "audio/wav", "data": data}}],
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 13, "totalTokenCount": 18},
            },
        )


if __name__ == "__main__":
    fake = FakeGoogle(int(sys.argv[1]))
    fake.delay = 0.4
    # Lets the browser tests exercise a scene that fails once, then succeeds on resume.
    fake.failures = []
    fake.fail_text = {"[always-fail]": (400, "This text was rejected by the test server.")}
    print(f"fake Google API on {fake.url}", file=sys.stderr)
    fake.server.serve_forever()
