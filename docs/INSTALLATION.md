# Installation

| Needed | Version | For |
| --- | --- | --- |
| Python | 3.11 or newer | backend and CLI |
| Node.js | 20.9 or newer | building the dashboard; not needed afterwards |
| FFmpeg | any recent | MP3 export, sample rate or channel conversion; optional |

This project was developed and tested on Linux (Ubuntu under WSL2). The macOS and Windows steps below use the same portable script but have not been run on those systems.

## Linux and WSL

```bash
sudo apt install python3 python3-venv ffmpeg     # Debian and Ubuntu
python3 start.py
```

Install Node.js from <https://nodejs.org> or with nvm. Under WSL, keep the project inside the Linux file system (for example `~/tools`), not under `/mnt/c`, and open <http://127.0.0.1:8765> in your Windows browser.

## macOS

```bash
brew install python node ffmpeg
python3 start.py
```

## Windows

In PowerShell:

```powershell
winget install Python.Python.3.12 OpenJS.NodeJS.LTS Gyan.FFmpeg
py start.py
```

The command line tool is then `.venv\Scripts\voice.exe`.

## What `start.py` does

1. Creates `.venv` and installs the Python packages.
2. Builds the dashboard into `frontend/out`. If Node.js is missing it says so and continues; the CLI and API work without the dashboard.
3. Starts the server. The first two steps are skipped until something changes.

Use `python3 start.py --setup-only` to install without starting. To do it by hand:

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
(cd frontend && npm ci && npm run build)
.venv/bin/voice server
```

## Configuration

Copy `.env.example` to `.env`, or let `voice setup` and the Settings page write it. Real environment variables win over `.env`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `GEMINI_API_KEY` | | Google AI Studio key |
| `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` | , `global` | Google Cloud with ADC |
| `VOICE_GOOGLE_AUTH_MODE` | `auto` | `auto`, `api_key` or `adc` |
| `VOICE_PORT` | `8765` | server port |
| `VOICE_HOST` | `127.0.0.1` | loopback addresses only; anything else is refused |
| `VOICE_DATA_ROOT` | `<repo>/data` | database, previews, access token and, unless you chose another output folder, projects and sounds |
| `VOICE_MODELS` | the two Gemini 3.8 TTS models | comma-separated model ids to offer |
| `VOICE_DEV_ORIGINS` | | extra localhost origins, for `next dev` |
| `VOICE_LOG_LEVEL` | `INFO` | server log level (the CLI uses `WARNING` unless set) |
| `VOICE_STUDIO_HOME`, `VOICE_ENV_FILE` | repository, `<home>/.env` | relocate the installation |
| `VOICE_DISABLE_KEYRING` | | set to `1` to never use the OS keyring |

### Output folder

Projects, sound effects and background music can live outside the data directory. Choose the folder in **Settings**, or run:

```bash
voice setup --output-folder 'C:\Users\me\Documents\Audio'   # WSL accepts Windows paths; use single quotes
voice setup --output-folder ''                               # back to the default
```

The folder will contain `projects`, `sfx` and `background`. Existing files are copied, checked and then removed from the old folder. The choice is stored in the database and works immediately, without a restart. The database itself stays in the data directory, because SQLite can be damaged on `/mnt/c` or in a folder that OneDrive synchronises.

## Update, back up, remove

- **Update:** replace the files and run `python3 start.py`. The database migrates itself.
- **Back up:** stop the server and copy the data directory, plus the output folder if you chose another one.
- **Remove:** delete the project folder. A key saved in the OS keyring is removed with **Remove key** in Settings; do that first.

## Working on the dashboard

```bash
# .env: VOICE_DEV_ORIGINS=http://localhost:3000
voice server                      # terminal 1
cd frontend && npm run dev        # terminal 2, http://localhost:3000
```
