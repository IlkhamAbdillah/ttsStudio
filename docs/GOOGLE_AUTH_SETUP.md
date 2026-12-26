# Google credentials

There are two separate ways to reach Gemini TTS. Credentials for one do not work for the other.

| | Gemini API key | Google Cloud (ADC) |
| --- | --- | --- |
| Get it from | Google AI Studio | a Google Cloud project with billing |
| Best for | getting started, one person | companies, central billing and access control |
| API used here | Interactions API, `v1beta` | `generate_content` on the Gemini Enterprise Agent Platform (Vertex AI) |
| Single voice, two-speaker dialogue | documented | documented |
| Voice catalogue, voice design (Preview) | documented | Google lists the Voices API as a preview in `global` |
| Checked against the real service by this project | single-voice English narration | no |

"Documented" means Google's documentation describes it. What *your* credentials can do is reported by `voice doctor`, which never assumes.

## Option A: API key

1. Create a key at <https://aistudio.google.com/apikey>.
2. Store it in one of these ways:
   - Dashboard: **Settings**, Gemini API key.
   - Terminal: `voice setup` asks for it without showing it.
   - Automation: `voice setup --api-key-stdin --json < key.txt`
   - Environment: `export GEMINI_API_KEY=...`
3. Run `voice doctor --live`.

The key goes to the operating system's keyring when there is one, otherwise to `.env` with permissions `0600`. It is never written to the database, logs, metadata or browser. There is deliberately no `--api-key` option, because arguments end up in shell history.

On Google's free tier, content may be used to improve Google's products. Check the current terms and prices at <https://ai.google.dev/gemini-api/docs/pricing>.

## Option B: Google Cloud

1. Install the gcloud CLI and choose a project with billing enabled.
2. Enable the API and sign in:

   ```bash
   gcloud services enable aiplatform.googleapis.com --project MY_PROJECT
   gcloud auth application-default login
   gcloud auth application-default set-quota-project MY_PROJECT
   ```

3. Your account needs permission to call models, normally the **Vertex AI User** role (`roles/aiplatform.user`).
4. Tell the app:

   ```bash
   voice setup --google-project MY_PROJECT --auth-mode adc
   voice doctor --live
   ```

A service account works too, through `GOOGLE_APPLICATION_CREDENTIALS`. Keep its key file outside this folder. Leave the location at `global`.

The role and API names above are the usual ones for Vertex AI. Google's Cloud TTS page could not be opened while building this, so follow Google's page if it differs: <https://docs.cloud.google.com/vertex-ai/generative-ai/docs/speech/text-to-speech>.

## Which one is used?

`VOICE_GOOGLE_AUTH_MODE=auto` uses the API key if there is one, otherwise the Google Cloud project. Set `api_key` or `adc` to decide yourself.

## Reading `voice doctor`

| Status | Meaning |
| --- | --- |
| `verified` | a real call with your credentials succeeded |
| `documented` | Google documents it, but it has not been tried with your credentials |
| `unavailable` | Google refused it, or there are no credentials |
| `unknown` | the check could not finish, for example offline or rate limited |

The checks list models and voices, which is free. Generation only becomes `verified` after real audio: `voice doctor --live`, or any normal generation.
