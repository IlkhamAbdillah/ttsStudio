"""Regenerate shared/schemas from the backend's Pydantic models and OpenAPI document."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "shared" / "schemas"


def build() -> dict[str, dict]:
    from voice_studio.api.app import create_app
    from voice_studio.config import load_config
    from voice_studio.schemas import BatchManifest, GenerateRequest, VoiceCreate

    schemas = {
        "batch-manifest.schema.json": BatchManifest.model_json_schema(),
        "generate-request.schema.json": GenerateRequest.model_json_schema(),
        "voice-profile.schema.json": VoiceCreate.model_json_schema(),
    }
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        environ = {**os.environ, "VOICE_DATA_ROOT": tmp}
        app = create_app(load_config(environ))
        schemas["openapi.json"] = app.openapi()
        app.state.studio.db.close()
    return schemas


if __name__ == "__main__":
    for name, schema in build().items():
        (OUT / name).write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n", "utf-8")
        print(OUT / name)
