# Architecture

```text
Browser ──► static dashboard ─┐
curl / agents ──► REST API ───┼─► FastAPI app ─► services ─► provider adapter ─► Google
voice CLI ──► HTTP, or the ───┘                     │
              same app in-process                   └─► SQLite + data directory
```

```text
backend/voice_studio/   api/ (HTTP, security)  services/ (all logic)  providers/ (Google)  audio, db, paths, config
backend/tests/          unit, API and adapter tests with a fake Google server
cli/voice_cli/          thin client; cli/tests/
frontend/               Next.js, Tailwind, shadcn/ui; frontend/e2e/ browser tests
shared/                 JSON Schemas and OpenAPI (generated), example manifests
scripts/                schema export      docs/      data/ (local, ignored by git)
```

## Decisions

- **One process.** The dashboard is a static export served by FastAPI, so there is no Node.js server at run time and no second port.
- **The CLI only speaks the REST contract.** With no server running it loads the same FastAPI app in-process. There is a single code path and no duplicated logic.
- **Everything is a job.** Single lines and batches use the same engine, stored in SQLite, so all of it can be resumed. A heartbeat marks jobs of a crashed process as `interrupted`.
- **Validate, then publish.** Audio goes to a temporary file, is decoded by two independent readers, and only then renamed into place together with its sidecar, `project.json` and database row. A failed overwrite leaves the old audio untouched.
- **Retries happen in one place.** The SDK's own retries are off. Timeouts, 429 and 5xx are retried with exponential backoff and jitter, honouring `Retry-After`. Invalid requests, rejected credentials and spent daily quotas are not. A rejected key stops the rest of the batch.
- **Cancelling is cooperative.** A request already sent to Google is finished and kept, because it has been paid for.
- **The output folder can move; the database cannot.** Projects may be kept on a Windows or cloud-synchronised drive, but SQLite needs a local one. A move copies and checks every file, switches in one transaction, and only then deletes the old copies.
- **Database changes** are an ordered list in `db.py`, tracked with SQLite's `user_version`.

## Voice identity and performance

A profile fixes the provider voice id, languages, accent and character. Style and pace belong to a scene and never change the voice.

- Pace is sent as style text ("speaking slowly"), because Google documents no numeric control. Metadata keeps both your `style` and the `effective_style` that was sent.
- Accent and character are notes for you. Google advises against putting permanent traits in the style, so they are stored but not sent.
- Google detects the language from the text. The language you choose is used to check that the voice profile fits and is recorded in metadata; it is not sent.

## Sounds and edits

- **The `sfx` and `background` folders are the source of truth.** They are read on every request, so files copied in by hand appear. The database only stores descriptions.
- **An edit is a normal entry in a project**, so it can be played, renamed, exported and found like generated audio. Its metadata has an `edit` block with the source and settings, and no usage, because nothing was generated. A cut keeps the full transcript of its source; `transcript_may_be_incomplete` marks that.
- **Edits are exact to the sample.** An unchanged cut of 16-bit audio is identical to the original samples. Fades are linear. The dashboard preview uses the same calculation in the browser.

## Dialogue

Two speakers with prebuilt voices are sent as one request. Google allows at most two, and no custom voices, so anything else is generated turn by turn and joined as decoded PCM frames with a configurable pause. The original turns are kept in `originals/`, and `turn_timings` records their exact positions. Native two-speaker audio has no timings, because Google reports none.

## Google facts this relies on

Read on 2026-12-26 at `aistudio.google.com/docs` (speech generation, voice design, model and deprecation pages) and checked against google-genai 3.12:

- `gemini-3.8-flash-tts` and `gemini-3.8-flash-lite-tts`: 8,192 input and 16,384 output tokens; 25 audio tokens per second, about 10.9 minutes per request.
- API version `v1beta` is required; the SDK defaults to `v1`.
- Responses are WAV, 24 kHz, 16-bit, mono.
- Older TTS preview models may be shut down from 2027-01-30, so they are not offered.

Requests set `store: false`, so Google does not keep interactions for later retrieval. Google's data-use terms still apply.

**Not verified:**

- Live use is confirmed only for single-voice English narration with an AI Studio key (2026-12-26). Two-speaker dialogue, Indonesian and voice design have only been tested against a local fake server that the real SDK talks to.
- Google Cloud's documentation page could not be opened. That path follows the SDK's types and search extracts of the page (`enterprise=True`, location `global`, `generate_content`, exactly two speakers). It sits behind the same adapter.
- Voice replication (cloning) needs recorded consent and is not implemented.

A new model with the same request format only needs `VOICE_MODELS`. A different provider needs a class implementing `providers/base.py`.

## Security

- Only loopback addresses can be bound. Requests with any other `Host` header are refused, which stops DNS rebinding.
- Changes need the random token in `data/.runtime/token` (mode `0600`). The dashboard gets a derived `HttpOnly`, `SameSite=Strict` cookie, valid only from an allowed origin.
- Read requests need no token, so other programs and users on this computer can read transcripts and audio while the server runs. On a shared machine, use the CLI without the server.
- Keys live in the environment, the OS keyring or `.env` (`0600`). Error messages are redacted.
- Ids and file names are allow-listed, and resolved paths must stay inside the data directory or the output folder, including through symbolic links.
- FFmpeg runs without a shell, with a time limit and only local file protocols.
- Bodies are limited to 4 MB (300 MB for sound files), scenes to 8,000 characters and batches to 500 scenes.
