# AI Voice Studio

AI Voice Studio turns scripts into narration on your own computer, using Google's Gemini text-to-speech models. It is made for educational videos in English and Indonesian. It also keeps your sound effects and background music in one place, and has a simple audio editor.

You can use it in three ways: a web dashboard for people, a `voice` command for Claude Code and other coding agents, and a REST API for everything else. All three share the same backend, voices and project files.

![Overview page with recent audio and the status of the Google connection](docs/images/overview.png)

**Contents:** [Why this project exists](#why-this-project-exists) · [Screenshots](#screenshots) · [Main features](#main-features) · [Tech stack](#tech-stack) · [Project structure](#project-structure) · [How to use it](#how-to-use-it) · [References](#references)

## Why this project exists

An educational video needs many short narration clips, not one long recording. Making them one at a time in a web page causes the same problems every time:

- **The narrator changes.** Voice settings have to be entered again for every scene. Here, a saved voice profile keeps the same character throughout.
- **Files get lost.** Here, every clip is stored in its project, next to a record of the text, voice and model that made it.
- **One failure spoils the batch.** Here, finished scenes are kept and only the missing ones are generated again.
- **Coding agents cannot click through a website.** Here, an agent can run one command and get back JSON with the path of each audio file, ready for the video.

## Screenshots

*The screenshots use demo data.*

**Generate:** write a line, choose a voice, describe the delivery and compare takes.

![Generate page with text, voice, style and a finished take](docs/images/generate.png)

**Batch:** generate a whole script and follow each scene.

![Batch page with a JSON manifest and four finished scenes](docs/images/batch.png)

**Voices:** keep a reusable profile for each character.

![Voices page with an Indonesian and an English narrator](docs/images/voices.png)

**Audio library:** search, play, download and manage every clip.

![Audio library with search, filters and waveforms](docs/images/library.png)

**Audio editor:** cut a clip, add fades and set the volume.

![Audio editor with a waveform, start and end sliders, fades and volume](docs/images/editor.png)

**Sound effects and background music:** store files once and reuse them.

![Sound effects page with two stored files](docs/images/sound-effects.png)

## Main features

- **English and Indonesian narration**, with control over style and pace, and inline sounds such as `<short pause>` and `<laugh>`.
- **Voice profiles** built on Google's voices. You can also design a voice from a written description (Preview).
- **Batch generation** from JSON. Batches can be checked first, stopped, resumed, or run again for selected scenes.
- **Dialogue** between two or more speakers in one audio file.
- **Projects and scripts**, including import of `.txt`, `.md` and `.json` files.
- **Sound effects and background music** folders. Add files in the dashboard or just copy them in; Claude can search them and use them directly.
- **Audio editor** to cut by slider or timestamp, fade in and out, change the volume and save a new file in a project. The original is not changed.
- **WAV by default, MP3 when you want it.** Google's original audio is kept whenever the output is converted or joined.
- **Safe by default.** Existing audio is not replaced unless you ask, and new audio is checked before it is saved.
- **Built for agents**, with JSON output, absolute file paths and clear exit codes.
- **Private to your computer.** The server only accepts local connections, and your API key is never shown in the browser. The text you generate is sent to Google.

A profile keeps the same voice, but each generation still sounds slightly different. Voice cloning is not included.

## Tech stack

| Part | Technology |
| --- | --- |
| Speech | Gemini 3.8 Flash TTS and Flash-Lite TTS, through the official `google-genai` SDK |
| Backend | Python, FastAPI, Pydantic, SQLAlchemy, SQLite |
| Command line | Typer, httpx |
| Dashboard | Next.js, React, TypeScript, Tailwind CSS, shadcn/ui |
| Audio | SoundFile, Python `wave`, FFmpeg |
| Tests | Pytest, Playwright, Ruff, ESLint |

The dashboard is built into static files that the Python server delivers, so only one program runs. [Architecture](docs/ARCHITECTURE.md) explains the design.

## Project structure

```text
ttsStudio/
├── start.py        installs, builds and starts everything
├── backend/        API, generation engine, Google adapter and tests
├── cli/            the voice command and its tests
├── frontend/       web dashboard and browser tests
├── shared/         JSON schemas and example batches
├── scripts/        schema export
├── docs/           guides and screenshots
└── data/           your projects and audio (not tracked by Git)
```

### Where files are saved

Everything you make or add is in one **output folder**, with subfolders for projects, sound effects and background music. By default it is `data/`. To use another folder, open **Settings**, enter it under **Output folder** and select **Save and move files**. Existing files move with it. Under WSL you can paste a Windows path such as `C:\Users\me\Documents\Audio`.

```text
output folder/
├── projects/
│   └── science-education/
│       ├── audio/          finished and edited WAV files, and MP3 files if you made any
│       ├── metadata/       one JSON file per clip: text, voice, model, format, usage
│       ├── originals/      Google's original audio, if the output was converted or joined
│       ├── scripts/        imported scripts
│       └── project.json    scenes in order, with their files
├── sfx/                    your sound effects
└── background/             your background music
```

For example, scene `scene_001` is saved as `projects/science-education/audio/scene_001.wav`. The database and voice previews always stay in `data/`.

## How to use it

### 1. Install and start

You need Python 3.11 or newer and Node.js 20.9 or newer. FFmpeg is needed for MP3 files and format conversion.

```bash
python3 start.py
```

The first run installs the packages and builds the dashboard. Open <http://127.0.0.1:8765>. Press Ctrl+C in the terminal to stop.

See [Installation](docs/INSTALLATION.md) for Linux, WSL, macOS and Windows.

### 2. Connect Google

Create a Gemini API key in [Google AI Studio](https://aistudio.google.com/apikey) and paste it in **Settings**. Then select **Test generation** to try one real sentence.

Generating audio uses your Google quota and may cost money. See [Google credentials](docs/GOOGLE_AUTH_SETUP.md) for Google Cloud and other options.

### 3. Use the dashboard

1. Open **Generate**, write the text and choose a voice.
2. Choose a project and select **Generate audio**.
3. Play or download the result, or find it later in **Audio library**.

To shorten or fade a clip, select the scissors next to it, or open **Audio editor**. To store reusable sounds, open **Sound effects** or **Background music**.

For a whole script, open **Batch** and select **Load example** to see the format.

### 4. Use the command line or Claude Code

The commands work without the dashboard. On Linux and macOS, make `voice` available everywhere by running this once in the project folder:

```bash
mkdir -p ~/.local/bin
ln -s "$PWD/.venv/bin/voice" ~/.local/bin/voice
```

If the command is not found, add `~/.local/bin` to your `PATH`. Then:

```bash
# Check the connection
voice doctor

# Generate one clip in English, and one in Indonesian with an MP3 copy
voice generate "Welcome to our science lesson!" --voice professor_alex --json
voice generate "Tahukah kamu bagaimana alam semesta terbentuk?" \
  --voice narrator_indonesia --language id-ID --mp3 --json

# Generate a whole script
voice batch shared/examples/science-education.json --create-project --json

# Retry only the scenes that failed, using the job id from the batch result
voice batch --resume JOB_ID --json

# Find a stored sound, then cut, fade and save it in a project
voice sfx list --search whoosh --json
voice edit "sfx:whoosh.wav" --project science-education --name whoosh_short \
  --start 0:00.2 --end 0:01.5 --fade-out 0.3 --volume 80 --json

# Make an MP3 from existing audio
voice export science-education/scene_001
```

With `--json`, the result lists the generated files in `outputs`:

```json
{ "ok": true, "status": "completed", "outputs": ["/path/to/ttsStudio/data/projects/science-education/audio/scene_001.wav"] }
```

The real result contains more fields. The [CLI reference](docs/CLI_REFERENCE.md) lists every command and exit code.

### 5. Run the tests

```bash
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest

cd frontend
npm ci
npx playwright install chromium
npm run test:e2e
```

These tests use a local stand-in for Google, so they need no API key and use no quota.

## References

**Project guides**

- [Installation](docs/INSTALLATION.md)
- [Google credentials](docs/GOOGLE_AUTH_SETUP.md)
- [CLI reference](docs/CLI_REFERENCE.md)
- [API reference](docs/API_REFERENCE.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)

**Google documentation**

- [Speech generation](https://aistudio.google.com/docs/speech-generation)
- [Gemini 3.8 Flash TTS](https://aistudio.google.com/docs/models/gemini-3.8-flash-tts)
- [Voice design](https://aistudio.google.com/docs/voice-design)
- [Model retirement dates](https://aistudio.google.com/docs/deprecations)
- [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing)

**Main tools**

- [FastAPI](https://fastapi.tiangolo.com/), [Typer](https://typer.tiangolo.com/), [Next.js](https://nextjs.org/docs), [shadcn/ui](https://ui.shadcn.com/), [FFmpeg](https://ffmpeg.org/documentation.html)
