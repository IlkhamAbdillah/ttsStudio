# CLI reference

`voice COMMAND --help` shows every option. If the server is running for the same data directory, commands go through it. If not, the same application runs inside the command. Results are identical.

## Output for agents

Add `--json` to any command except `server`. Stdout is then one JSON object; progress and logs go to stderr.

```json
{ "ok": true, "status": "completed", "outputs": ["/abs/path/scene_001.wav"], "job": { "id": "job_…", "scenes": [] } }
{ "ok": false, "error": { "code": "invalid_voice", "message": "…", "hint": "…", "retryable": false }, "exit_code": 2 }
```

Partly failed batches return `ok: false` together with the `outputs` that did succeed.

### Exit codes

| Code | Meaning | What to do |
| --- | --- | --- |
| 0 | success | |
| 1 | unexpected error | read stderr |
| 2 | invalid input | fix the request |
| 3 | credentials missing or rejected | `voice doctor` |
| 4 | Google refused, or the audio was invalid | read `error`, change the text |
| 5 | some scenes failed | `voice batch --resume JOB` |
| 6 | not found | check the id |
| 7 | output exists, or already running | `--overwrite`, or wait |
| 8 | temporary: rate limit, timeout, offline | wait, then resume |
| 130 | interrupted or cancelled | resume when ready |

## Setup and diagnosis

| Command | Purpose |
| --- | --- |
| `voice setup` | prepare the data directory, move the output folder and store credentials: `--output-folder`, `--api-key-stdin`, `--storage auto\|keyring\|env_file`, `--google-project`, `--google-location`, `--auth-mode` |
| `voice doctor [--live]` | check installation, credentials, models and features; `--live` generates one sentence |
| `voice models [--refresh]` | configured models and whether you can use them |
| `voice voices` | Google's voices: `--search`, `--language`, `--gender`, `--limit`, `--refresh` |
| `voice status [JOB]` | overview, or one job |
| `voice server` | dashboard and API until Ctrl+C |

## `voice generate`

```bash
voice generate "Hello, class!" --voice professor_alex --project science --style "excited" --pace slow --mp3
voice generate --text-file intro.txt --voice narrator_indonesia --language id-ID --scene intro --overwrite
echo "Hello" | voice generate - --voice google:Kore
```

| Option | Meaning |
| --- | --- |
| `--voice`, `-v` | profile id, or `google:NAME` |
| `--language`, `-l` | `en-US`, `en-GB`, `en-AU`, `en-IN` or `id-ID` |
| `--project`, `-p` | default `default`, which is created for you |
| `--scene` | scene id; without it a new one is made, so nothing is replaced |
| `--style`, `-s`, `--pace`, `--model`, `-m` | delivery |
| `--output-filename` | name inside the project, ending in `.wav` |
| `--mp3`, `--overwrite`, `--no-wait` | |

At most 8,000 characters per scene, so that the audio fits in one response. Text is spoken word for word; directions belong in `--style`. Short sounds can go inline: `<short pause>`, `<long pause>`, `<breath>`, `<sigh>`, `<laugh>`, `<gasp>`.

## `voice batch`

```bash
voice batch manifest.json --create-project --json
voice batch manifest.json --dry-run                      # validate, no quota
voice batch manifest.json --scene scene_004 --overwrite  # regenerate one scene
voice batch --resume job_1234567890ab
```

`-` reads the manifest from stdin. The schema is [shared/schemas/batch-manifest.schema.json](../shared/schemas/batch-manifest.schema.json), with examples in [shared/examples](../shared/examples).

```json
{
  "project_id": "science-education",
  "default_language": "en-US",
  "default_voice_id": "professor_alex",
  "scenes": [
    { "id": "scene_001", "text": "Welcome!", "style": "warm", "pace": "normal", "output_filename": "intro.wav" },
    { "id": "scene_002", "language": "id-ID", "voice_id": "narrator_indonesia", "text": "Selamat datang!" },
    { "id": "scene_003", "dialogue": [
      { "speaker": "Ann", "voice_id": "google:Kore", "text": "Why is the sky blue?" },
      { "speaker": "Ben", "voice_id": "google:Puck", "text": "Scattered light!", "style": "upbeat" }
    ] }
  ]
}
```

- All scenes are validated first. One invalid scene stops the batch before any quota is used.
- Scenes with matching audio are reused (`skipped`). Changed scenes fail with `output_exists` unless `--overwrite` is given.
- `--no-wait` returns the job immediately and needs a running server. Follow it with `voice status JOB`, stop it with `voice cancel JOB`.

## Audio

| Command | Purpose |
| --- | --- |
| `voice inspect REF` | metadata plus an integrity check. `REF` is an audio id, `PROJECT/SCENE` or a file path |
| `voice export REF [--format mp3\|wav] [--to PATH] [--bitrate 192] [--overwrite]` | export or copy |

## Sound effects and background music

```bash
voice sfx list [--search "door bell"] --json      # `path` is the absolute path of each file
voice sfx add ~/Downloads/whoosh.wav [--name NAME] [--description "Fast transition"] [--overwrite]
voice music list --json
voice music add ~/Music/calm.mp3 --description "Calm piano, good for introductions"
```

Files are `.wav`, `.mp3`, `.flac` or `.ogg`, up to 300 MB. Search looks at names and descriptions. Files copied into the `sfx` and `background` folders by hand appear too, including those in subfolders.

## `voice edit`

```bash
voice edit science/intro --project science --name intro_short --start 0:01.2 --end 0:08 --fade-out 1
voice edit "music:calm.mp3" --project science --name music_intro --end 20 --fade-in 2 --fade-out 3 --volume 40
```

The source is an audio id, `PROJECT/SCENE`, the path of a generated file, `sfx:FILE` or `music:FILE`. It is never changed. Times are seconds (`83.5`) or `m:ss.mmm`. Volume is a percentage from 1 to 400.

The result is a WAV file in the project, with the sample rate and channels of the source. `--overwrite` replaces an earlier edit, never generated audio. If the volume is so high that audio is distorted, stderr says so and `edit.clipped_samples` is above 0. Editing is local and uses no quota.

## Voices and projects

```bash
voice voice list [--language id-ID] [--search TEXT]
voice voice create "Coach Kim" --provider-voice Puck --style "energetic" [--id coach] [--also id-ID]
voice voice create "Old Sailor" --design "A gravelly, kind old sailor telling stories."   # Preview, uses quota
voice project create "Ocean Life" [--id ocean] [--language id-ID]
voice project list [--archived]
voice project show ocean
```

Editing, duplicating, archiving and deleting are available in the dashboard and the API.
