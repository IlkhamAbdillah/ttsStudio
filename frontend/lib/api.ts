export type ApiProblem = {
  code: string;
  message: string;
  retryable: boolean;
  hint?: string;
  details?: { errors?: { field: string; problem: string }[]; scenes?: { scene_id: string; message: string; hint?: string }[] };
};

export class ApiError extends Error {
  constructor(public problem: ApiProblem) {
    super(problem.message);
  }
}

const BASE = "/api/v1";
let session: Promise<unknown> | null = null;

/** The backend answers with an HttpOnly cookie; no token ever reaches this code. */
function ensureSession() {
  session ??= fetch(`${BASE}/session`, { credentials: "same-origin" }).catch(() => {
    session = null;
  });
  return session;
}

export async function api<T>(path: string, init: { method?: string; body?: unknown; file?: Blob } = {}): Promise<T> {
  const method = init.method ?? (init.body === undefined ? "GET" : "POST");
  if (method !== "GET") await ensureSession();
  const send = () =>
    fetch(`${BASE}${path}`, {
      method,
      credentials: "same-origin",
      headers: init.body === undefined ? undefined : { "Content-Type": "application/json" },
      body: init.file ?? (init.body === undefined ? undefined : JSON.stringify(init.body)),
    });
  let response: Response;
  try {
    response = await send();
    if (response.status === 401) {
      session = null;
      await ensureSession();
      response = await send();
    }
  } catch {
    throw new ApiError({
      code: "server_unreachable",
      message: "The local server is not responding.",
      retryable: true,
      hint: "Check that `voice server` is still running.",
    });
  }
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(
      payload?.error ?? { code: "http_error", message: `The server answered with status ${response.status}.`, retryable: false },
    );
  }
  return payload as T;
}

export function query(params: Record<string, string | number | boolean | null | undefined>) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export function problemOf(error: unknown): ApiProblem {
  if (error instanceof ApiError) return error.problem;
  return { code: "unexpected", message: error instanceof Error ? error.message : "Something went wrong.", retryable: false };
}

export const fileUrl = (id: string, format: "wav" | "mp3" = "wav", download = false) =>
  `${BASE}/audio/${id}/file${query({ format, download: download || undefined })}`;
export const soundUrl = (kind: SoundKind, name: string, download = false) =>
  `${BASE}/sounds/${kind}/file${query({ name, download: download || undefined })}`;
export const sampleUrl = (voiceId: string) => `${BASE}/voices/${voiceId}/sample`;

export type Pace = "slow" | "normal" | "fast";
export type CheckStatus = "verified" | "documented" | "unavailable" | "unknown";
export type Check = { status: CheckStatus; detail: string; preview: boolean };
export type Credentials = {
  mode: "api_key" | "adc";
  configured: boolean;
  source: string | null;
  project: string | null;
  location: string | null;
  api: string;
};
export type Capabilities = {
  provider: string;
  credentials: Credentials;
  connected: boolean;
  models: Record<string, Check>;
  features: Record<string, Check>;
  error: ApiProblem | null;
  checked_at: string;
};
export type Project = {
  id: string;
  name: string;
  description: string;
  default_language: string;
  archived: boolean;
  scene_count: number;
  total_duration_seconds: number;
  updated_at: string;
  path: string;
};
export type Voice = {
  id: string;
  name: string;
  provider: string;
  provider_voice_id: string;
  kind: "prebuilt" | "designed";
  language: string;
  additional_languages: string[];
  accent: string;
  character_description: string;
  default_style: string;
  default_pace: Pace;
  tags: string[];
  favorite: boolean;
  has_sample: boolean;
};
export type ProviderVoice = {
  id: string;
  name: string;
  description: string;
  language: string | null;
  accent: string | null;
  gender: string | null;
  kind: string;
};
export type ProviderVoices = { source: "live" | "documentation"; warning: string | null; total: number; voices: ProviderVoice[] };
export type Audio = {
  id: string;
  scene_id: string;
  project_id: string;
  filename: string;
  transcript: string;
  language: string | null;
  model: string | null;
  provider_voice_id: string | null;
  voice_profile: { id: string; name: string } | null;
  dialogue: { speaker: string; text: string }[] | null;
  effective_style: string | null;
  duration_seconds: number;
  sample_rate: number;
  channels: number;
  encoding: string;
  file_size_bytes: number;
  generated_at: string;
  output_path: string;
  metadata_path: string;
  mp3_path: string | null;
  file_exists: boolean;
  sha256: string;
  edit?: {
    source: string;
    start_seconds: number;
    end_seconds: number;
    fade_in_seconds: number;
    fade_out_seconds: number;
    volume_percent: number;
    clipped_samples: number;
    transcript_may_be_incomplete: boolean;
  };
};
export type SoundKind = "sfx" | "music";
export type Sound = {
  ref: string;
  kind: SoundKind;
  name: string;
  description: string;
  path: string;
  readable: boolean;
  duration_seconds: number | null;
  sample_rate: number | null;
  channels: number | null;
  file_size_bytes: number;
  modified_at: string;
};
export type Sounds = { kind: SoundKind; folder: string; display_folder: string; total: number; items: Sound[] };
export type AudioPage = { total: number; items: Audio[] };
export type JobStatus = "queued" | "running" | "completed" | "partial" | "failed" | "cancelled" | "interrupted";
export type SceneStatus = "pending" | "running" | "succeeded" | "skipped" | "failed" | "cancelled";
export type JobSummary = {
  id: string;
  kind: "single" | "batch";
  project_id: string;
  status: JobStatus;
  cancel_requested: boolean;
  overwrite: boolean;
  total: number;
  counts: Record<SceneStatus, number>;
  resumable: boolean;
  created_at: string;
  finished_at: string | null;
};
export type JobScene = {
  scene_id: string;
  status: SceneStatus;
  attempts: number;
  text: string;
  error: ApiProblem | null;
  audio_id: string | null;
  duration_seconds: number | null;
};
export type Job = JobSummary & { scenes: JobScene[]; deduplicated?: boolean };
export type Status = {
  version: string;
  data_root: string;
  project_count: number;
  archived_project_count: number;
  voice_profile_count: number;
  active_jobs: JobSummary[];
  recent_jobs: JobSummary[];
  recent_audio: Audio[];
  usage: {
    audio_seconds: number;
    scenes: number;
    scenes_with_reported_usage: number;
    tokens: { input_tokens?: number; output_tokens?: number; total_tokens?: number } | null;
  };
  credentials: Credentials;
};
export type Settings = {
  preferences: {
    default_model: string;
    default_language: string;
    default_voice_id: string | null;
    output_sample_rate: number;
    output_channels: number;
    auto_export_mp3: boolean;
    concurrency: number;
    max_attempts: number;
    request_timeout_seconds: number;
    dialogue_gap_ms: number;
  };
  google: { auth_mode: "auto" | "api_key" | "adc"; google_project: string | null; google_location: string };
  output_folder: { path: string; display_path: string; is_default: boolean; available: boolean };
  server: { host: string; port: number; data_root: string; env_file: string };
  credentials: Credentials;
  keyring_available: boolean;
  managed_by_environment: string[];
  configured_models: string[];
  ffmpeg_available: boolean;
  restart_required?: boolean;
  moved?: { projects: number; files: number; left_behind: string[] } | null;
};

export const isActive = (status: JobStatus) => status === "queued" || status === "running";
