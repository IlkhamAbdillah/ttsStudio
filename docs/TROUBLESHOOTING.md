# Troubleshooting

Start with `voice doctor`. It names what is wrong and usually how to fix it.

| Message | Fix |
| --- | --- |
| `missing_credentials` | Run `voice setup`, or add a key in Settings. |
| `authentication_failed`, "API key not valid" | Create a new key in AI Studio and save it again. An environment variable overrides a saved key. |
| `permission_denied` | The key or account may not use this API or model. For Google Cloud, check the API, billing and role in [credentials](GOOGLE_AUTH_SETUP.md). |
| `managed_by_environment` | The value comes from a real environment variable. Unset or change it there, then restart. |
| `provider_not_found` | The model or voice is not available to you. Compare with `voice models` and `voice voices`. |
| `rate_limited` | Wait, then `voice batch --resume JOB`. Lower "Scenes at the same time" in Settings. A daily quota needs a day or a paid tier. |
| `no_audio_returned` | Google declined the text or stopped early. Rephrase or shorten it, and keep directions in the style field. |
| `timeout` | Resume the job. For long scenes, raise the timeout in Settings. |
| `voice_language_mismatch` | Use a voice for that language, or add the language to the profile. |
| `output_exists` | The scene changed since it was generated. Use `--overwrite`, or a new scene id. |
| `already_running` | Another job has that scene. See `voice status`, then wait or `voice cancel JOB`. |
| `output_folder_missing` | The drive or folder is not connected. Restore it, or check the path in Settings. |
| `output_folder_failed` | Nothing was moved. Check free space and permissions, and close programs that have the files open. |
| `unsupported_audio` | The file is damaged or not WAV, MP3, FLAC or OGG. Convert it, for example `ffmpeg -i song.m4a song.mp3`. |
| `port_in_use` | The server may already be running (`voice status`). Otherwise set `VOICE_PORT`. |
| `tool_missing` | Install FFmpeg and make sure `ffmpeg` is on your `PATH`. |
| `keyring_unavailable` | Normal on WSL and servers. Use `--storage env_file`. |
| `unauthorized` | Send the token from `<data root>/.runtime/token`. Each data directory has its own. |

## Other situations

**The dashboard says it has not been built.** Install Node.js and run `python3 start.py`, or `npm ci && npm run build` in `frontend/`.

**A job is `interrupted`.** Its process stopped. Resume it from History or with `voice batch --resume JOB`; finished scenes are kept. After a crash it can take 45 seconds until a job is marked this way.

**The CLI and the dashboard show different projects.** They use different data directories. Compare `data_root` in `voice status --json` with Settings.

**Audio is reported as changed or missing.** The file was edited or moved outside the app. Generate the scene again with overwrite.

**Hearing the wrong accent or language.** Google detects the language from the text. Write whole sentences in one language, and pick a voice whose catalogue language matches.

**`python3 -m venv` fails on Debian or Ubuntu.** Run `sudo apt install python3-venv`.

**Database errors on a network or `/mnt/c` drive.** SQLite needs a local file system. Keep `VOICE_DATA_ROOT` in a local folder. Only the output folder may be on such a drive.

**Still stuck?** Set `VOICE_LOG_LEVEL=DEBUG` and run again. Logs go to stderr. Read them before sharing: they contain no keys, but may contain project names.
