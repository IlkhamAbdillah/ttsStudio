# API reference

Base URL `http://127.0.0.1:8765/api/v1`. Interactive documentation is at `/docs` while the server runs (that page loads its assets from a CDN). The same contract is in [shared/schemas/openapi.json](../shared/schemas/openapi.json).

## Authentication

`GET` requests need no token. Everything else needs the token that is generated for each data directory:

```bash
TOKEN=$(cat data/.runtime/token)
curl -s http://127.0.0.1:8765/api/v1/generate \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"text": "Hello, class!", "voice_id": "professor_alex"}'
```

Generation is asynchronous: the reply is `202` with a job. Poll `GET /jobs/{id}` until `status` is no longer `queued` or `running`.

## Errors

```json
{ "error": { "code": "voice_language_mismatch", "message": "…", "retryable": false, "hint": "…", "details": {} } }
```

| HTTP | Codes |
| --- | --- |
| 401 | `unauthorized` |
| 404 | `not_found` |
| 409 | `output_exists`, `already_running`, `conflict`, `capability_unavailable`, `nothing_to_resume`, `not_running` |
| 413, 421 | `payload_too_large` (4 MB, or 300 MB for sound files), `invalid_host` |
| 422 | `validation_error`, `invalid_scenes`, `invalid_voice`, `invalid_model`, `voice_language_mismatch`, `unsafe_path`, `confirmation_required` |
| 429 | `rate_limited` |
| 502, 504 | `authentication_failed`, `permission_denied`, `provider_rejected_request`, `provider_unavailable`, `no_audio_returned`, `invalid_audio`, `timeout` |
| 503 | `missing_credentials`, `tool_missing` |

Failures during generation appear in the job, as `scenes[].error`, in the same form.

## Endpoints

| Method and path | Purpose |
| --- | --- |
| `GET /health` | liveness and version |
| `GET /status` | counts, recent jobs and audio, reported usage |
| `GET /capabilities?refresh=` | what the credentials can do |
| `POST /capabilities/smoke-test?model=&language=` | one real sentence; uses quota |
| `GET /models`, `GET /languages` | |
| `GET /provider-voices?search=&language=&gender=` | Google's voices; `source` is `live` or `documentation` |
| `GET, POST /voices` | list (`language`, `search`, `favorite`), create |
| `GET, PATCH, DELETE /voices/{id}` | `DELETE` takes `delete_provider_voice` for designed voices |
| `POST /voices/{id}/duplicate`, `GET /voices/{id}/sample` | |
| `POST /voices/design` | Preview: create a voice from a description |
| `POST /previews`, `GET /previews/{id}` | short sample outside any project, cached |
| `GET, POST /projects` | `include_archived` |
| `GET, PATCH, DELETE /projects/{id}` | `DELETE` needs `confirm=<id>` |
| `GET /projects/{id}/manifest` | scene order and files |
| `GET, POST /projects/{id}/scripts`, `DELETE …/scripts/{file}` | |
| `GET /projects/{id}/scripts/{file}/manifest?voice_id=&language=` | turn a script into a batch manifest |
| `POST /generate` | one scene |
| `POST /batches` | `{manifest, overwrite, scene_ids, create_project}` |
| `POST /batches/validate` | dry run; the body is the manifest itself |
| `GET /jobs`, `GET /jobs/{id}` | `project_id`, `status`, `limit`, `offset` |
| `POST /jobs/{id}/cancel`, `POST /jobs/{id}/resume` | |
| `GET /audio` | `project_id`, `search`, `language`, `voice_id`, `order=recent\|scene`, `limit`, `offset` |
| `GET /audio/lookup?ref=` | by id, `project/scene` or absolute path |
| `GET, PATCH, DELETE /audio/{id}` | metadata, rename, delete |
| `GET /audio/{id}/file?format=wav\|mp3&download=` | the file |
| `POST /audio/{id}/export`, `GET /audio/{id}/verify` | make an MP3; check integrity |
| `POST /edits` | cut, fade, change volume: `{source, start_seconds, end_seconds, fade_in_seconds, fade_out_seconds, volume_percent, project_id, filename, overwrite}` |
| `GET /sounds/{sfx\|music}?search=` | stored files with absolute paths |
| `PUT /sounds/{kind}/file?name=&description=&overwrite=` | add a file; the body is the file, up to 300 MB |
| `GET, PATCH, DELETE /sounds/{kind}/file?name=` | play or download, rename or describe (`{new_name, description}`), delete |
| `GET, PATCH /settings` | preferences; server settings need a restart. `output_folder` moves all projects and sounds, and answers when that is done |
| `PUT, DELETE /settings/credentials` | write-only: the key is never returned |

## Job states

Job: `queued`, `running`, then `completed`, `partial`, `failed`, `cancelled` or `interrupted` (the process stopped).
Scene: `pending`, `running`, `succeeded`, `skipped` (matching audio reused), `failed`, `cancelled`.

Sending an identical batch while it is running returns the running job with `"deduplicated": true`. A different job for the same scene is refused with `already_running`.
