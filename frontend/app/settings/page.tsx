"use client";

import { useState } from "react";
import { CapabilityList } from "@/components/capability-list";
import { Confirm, Field, Loading, PageHeader, Panel, Problem, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Switch } from "@/components/ui/switch";
import { VoiceSelect } from "@/components/voice-select";
import { api, type Capabilities, type Settings } from "@/lib/api";
import { LANGUAGES } from "@/lib/format";
import { refresh, useAction, useCapabilities, useSettings } from "@/lib/hooks";

const reload = () => refresh("/settings", "/capabilities", "/provider-voices", "/status");
const SOURCES: Record<string, string> = {
  environment: "the GEMINI_API_KEY environment variable",
  env_file: "the .env file",
  keyring: "your system keyring",
};

function Credentials({ settings }: { settings: Settings }) {
  const { data: capabilities, mutate } = useCapabilities();
  const { busy, run } = useAction();
  const [key, setKey] = useState("");
  const [removing, setRemoving] = useState(false);
  const [google, setGoogle] = useState({
    auth_mode: settings.google.auth_mode,
    google_project: settings.google.google_project ?? "",
    google_location: settings.google.google_location,
  });
  const locked = settings.managed_by_environment;
  const { credentials } = settings;
  const keySet = credentials.mode === "api_key" && credentials.configured;
  return (
    <Panel title="Google credentials">
      <div className="grid gap-6">
        <form
          className="grid gap-3"
          onSubmit={async (e) => {
            e.preventDefault();
            const saved = await run("key", () => api<{ stored_in: string }>("/settings/credentials", { method: "PUT", body: { api_key: key.trim() } }), "API key saved");
            if (saved) {
              setKey("");
              reload();
            }
          }}
        >
          <Field
            label="Gemini API key"
            hint={
              locked.includes("api_key")
                ? "Set by an environment variable, so it cannot be changed here."
                : `Create one at aistudio.google.com/apikey. It is stored in ${settings.keyring_available ? "your system keyring" : `${settings.server.env_file}, readable only by you`}, and never shown again.`
            }
          >
            <Input
              type="password"
              autoComplete="off"
              value={key}
              onChange={(e) => setKey(e.target.value)}
              disabled={locked.includes("api_key")}
              placeholder={keySet ? `Configured in ${SOURCES[credentials.source ?? ""] ?? "settings"}` : "Paste your key"}
            />
          </Field>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={key.trim().length < 20 || busy !== null}>
              {busy === "key" && <Spinner />} Save key
            </Button>
            {keySet && !locked.includes("api_key") && (
              <Button type="button" variant="outline" onClick={() => setRemoving(true)}>
                Remove key
              </Button>
            )}
          </div>
        </form>

        <form
          className="grid gap-3 border-t pt-5"
          onSubmit={async (e) => {
            e.preventDefault();
            const changes = Object.fromEntries(Object.entries(google).filter(([k]) => !locked.includes(k)));
            if (await run("google", () => api("/settings", { method: "PATCH", body: changes }), "Google settings saved")) reload();
          }}
        >
          <p className="text-sm text-muted-foreground">
            To use a Google Cloud project instead, run <code className="font-mono text-xs">gcloud auth application-default login</code> in a terminal, then enter the project. An AI Studio key does not work for this.
          </p>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Use">
              <NativeSelect value={google.auth_mode} disabled={locked.includes("auth_mode")} onChange={(e) => setGoogle({ ...google, auth_mode: e.target.value as typeof google.auth_mode })}>
                <NativeSelectOption value="auto">API key if set, else Cloud</NativeSelectOption>
                <NativeSelectOption value="api_key">Always the API key</NativeSelectOption>
                <NativeSelectOption value="adc">Always Google Cloud</NativeSelectOption>
              </NativeSelect>
            </Field>
            <Field label="Cloud project">
              <Input value={google.google_project} disabled={locked.includes("google_project")} onChange={(e) => setGoogle({ ...google, google_project: e.target.value.trim() })} placeholder="my-project-id" />
            </Field>
            <Field label="Location" hint="TTS is served from global.">
              <Input value={google.google_location} disabled={locked.includes("google_location")} required onChange={(e) => setGoogle({ ...google, google_location: e.target.value.trim() })} />
            </Field>
          </div>
          <Button type="submit" variant="outline" className="justify-self-start" disabled={busy !== null}>
            {busy === "google" && <Spinner />} Save Google Cloud settings
          </Button>
        </form>

        <div className="grid gap-4 border-t pt-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-medium">What these credentials can do</h3>
            <div className="flex gap-2">
              <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => run("check", async () => mutate(await api<Capabilities>("/capabilities?refresh=true"), { revalidate: false }))}>
                {busy === "check" && <Spinner />} Check again
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={busy !== null || !capabilities?.connected}
                title="Generates one short sentence, which uses a little quota"
                onClick={() => run("smoke", () => api("/capabilities/smoke-test", { method: "POST" }), "Google generated a test sentence").then(reload)}
              >
                {busy === "smoke" && <Spinner />} Test generation
              </Button>
            </div>
          </div>
          {capabilities?.error && !capabilities.connected && capabilities.credentials.configured && <Problem error={new Error(capabilities.error.message)} />}
          <CapabilityList />
        </div>
      </div>
      <Confirm
        open={removing}
        title="Remove the API key?"
        description="Generation stops working until you add a key again. Your audio is not affected."
        action="Remove key"
        busy={busy === "remove"}
        onClose={() => setRemoving(false)}
        onConfirm={async () => {
          await run("remove", () => api("/settings/credentials", { method: "DELETE" }), "API key removed");
          setRemoving(false);
          reload();
        }}
      />
    </Panel>
  );
}

function Preferences({ settings }: { settings: Settings }) {
  const [form, setForm] = useState(settings.preferences);
  const { busy, run } = useAction();
  const set = (patch: Partial<typeof form>) => setForm({ ...form, ...patch });
  const numeric = (key: "concurrency" | "max_attempts" | "request_timeout_seconds" | "dialogue_gap_ms", min: number, max: number) => ({
    type: "number",
    min,
    max,
    required: true,
    value: Number.isNaN(form[key]) ? "" : form[key],
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => set({ [key]: e.target.valueAsNumber }),
  });
  return (
    <Panel title="Generation defaults">
      <form
        className="grid gap-4"
        onSubmit={async (e) => {
          e.preventDefault();
          if (await run("save", () => api("/settings", { method: "PATCH", body: form }), "Defaults saved")) reload();
        }}
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Model" hint="Model ids come from VOICE_MODELS in .env.">
            <NativeSelect value={form.default_model} onChange={(e) => set({ default_model: e.target.value })}>
              {settings.configured_models.map((m) => (
                <NativeSelectOption key={m} value={m}>
                  {m}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Language">
            <NativeSelect value={form.default_language} onChange={(e) => set({ default_language: e.target.value })}>
              {LANGUAGES.map((l) => (
                <NativeSelectOption key={l.code} value={l.code}>
                  {l.name}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Voice" hint="Used when a request names no voice.">
            <VoiceSelect language={form.default_language} value={form.default_voice_id ?? ""} onChange={(v) => set({ default_voice_id: v || null })} />
          </Field>
          <Field label="Sample rate" hint="Conversion uses FFmpeg and is recorded in the metadata.">
            <NativeSelect value={form.output_sample_rate} disabled={!settings.ffmpeg_available} onChange={(e) => set({ output_sample_rate: Number(e.target.value) })}>
              <NativeSelectOption value={0}>As generated (24 kHz)</NativeSelectOption>
              {[16000, 22050, 24000, 44100, 48000].map((r) => (
                <NativeSelectOption key={r} value={r}>
                  {r / 1000} kHz
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Channels">
            <NativeSelect value={form.output_channels} disabled={!settings.ffmpeg_available} onChange={(e) => set({ output_channels: Number(e.target.value) })}>
              <NativeSelectOption value={0}>As generated (mono)</NativeSelectOption>
              <NativeSelectOption value={1}>Mono</NativeSelectOption>
              <NativeSelectOption value={2}>Stereo</NativeSelectOption>
            </NativeSelect>
          </Field>
          <Field label="Scenes at the same time" hint="Lower this if you hit rate limits.">
            <Input {...numeric("concurrency", 1, 8)} />
          </Field>
          <Field label="Attempts per request" hint="Only temporary errors are retried.">
            <Input {...numeric("max_attempts", 1, 6)} />
          </Field>
          <Field label="Timeout in seconds">
            <Input {...numeric("request_timeout_seconds", 10, 900)} />
          </Field>
          <Field label="Pause between dialogue lines (ms)" hint="Only when lines are generated separately.">
            <Input {...numeric("dialogue_gap_ms", 0, 5000)} />
          </Field>
        </div>
        <Label className="flex items-center gap-2 font-normal">
          <Switch checked={form.auto_export_mp3} disabled={!settings.ffmpeg_available} onCheckedChange={(on) => set({ auto_export_mp3: on })} /> Also save an MP3 of every scene
        </Label>
        {!settings.ffmpeg_available && <p className="text-xs text-muted-foreground">MP3 and format conversion are off because FFmpeg is not installed.</p>}
        <Button type="submit" className="justify-self-start" disabled={busy !== null}>
          {busy && <Spinner />} Save defaults
        </Button>
      </form>
    </Panel>
  );
}

function OutputFolder({ settings }: { settings: Settings }) {
  const current = settings.output_folder;
  const [folder, setFolder] = useState(current.display_path);
  const [left, setLeft] = useState<string[]>([]);
  const { busy, run } = useAction();
  const move = async (key: string, target: string | null) => {
    const result = await run(key, () => api<Settings>("/settings", { method: "PATCH", body: { output_folder: target } }), "Output folder changed");
    if (!result) return;
    setFolder(result.output_folder.display_path);
    setLeft(result.moved?.left_behind ?? []);
    refresh("/settings", "/projects", "/audio", "/status", "/jobs", "/sounds");
  };
  return (
    <Panel title="Output folder">
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          void move("save", folder.trim());
        }}
      >
        <Field
          label="Save everything in"
          hint="Holds the folders projects, sfx and background. Existing files are moved when you save. Under WSL you can paste a Windows path, such as C:\Users\me\Documents\Audio."
          error={current.available ? undefined : "This folder is not available. Reconnect the drive or restore the folder."}
        >
          <Input className="font-mono text-xs" required maxLength={500} spellCheck={false} value={folder} onChange={(e) => setFolder(e.target.value)} />
        </Field>
        {left.length > 0 && (
          <p role="status" className="rounded-md border border-primary/30 bg-primary/10 p-3 text-sm break-words">
            Everything was moved, but these old copies could not be deleted: {left.join(", ")}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={busy !== null || !folder.trim() || folder.trim() === current.display_path}>
            {busy === "save" && <Spinner />} Save and move files
          </Button>
          {!current.is_default && (
            <Button type="button" variant="outline" disabled={busy !== null} onClick={() => void move("reset", null)}>
              {busy === "reset" && <Spinner />} Move back to the default folder
            </Button>
          )}
        </div>
      </form>
    </Panel>
  );
}

function Server({ settings }: { settings: Settings }) {
  const [form, setForm] = useState({ port: String(settings.server.port), data_root: settings.server.data_root });
  const [restart, setRestart] = useState(false);
  const { busy, run } = useAction();
  const locked = settings.managed_by_environment;
  const changes = {
    ...(form.port !== String(settings.server.port) ? { port: Number(form.port) } : {}),
    ...(form.data_root !== settings.server.data_root ? { data_root: form.data_root } : {}),
  };
  return (
    <Panel title="Local server">
      <form
        className="grid gap-4"
        onSubmit={async (e) => {
          e.preventDefault();
          const result = await run("save", () => api<Settings>("/settings", { method: "PATCH", body: changes }), "Server settings saved");
          if (result?.restart_required) setRestart(true);
        }}
      >
        <Field label="Address" hint="Only this computer can connect. This cannot be changed here.">
          <Input value={settings.server.host} disabled />
        </Field>
        <Field label="Port" hint={locked.includes("port") ? "Set by an environment variable." : undefined}>
          <Input type="number" min={1024} max={65535} required value={form.port} disabled={locked.includes("port")} onChange={(e) => setForm({ ...form, port: e.target.value })} />
        </Field>
        <Field label="App data directory" hint={locked.includes("data_root") ? "Set by an environment variable." : "Database and previews. Keep it on a local Linux, macOS or Windows drive, not in a synchronised folder. Files here are not moved for you."}>
          <Input className="font-mono text-xs" required value={form.data_root} disabled={locked.includes("data_root")} onChange={(e) => setForm({ ...form, data_root: e.target.value })} />
        </Field>
        {restart && (
          <p role="status" className="rounded-md border border-primary/30 bg-primary/10 p-3 text-sm">
            Saved. Restart the server to use the new values.
          </p>
        )}
        <Button type="submit" variant="outline" className="justify-self-start" disabled={busy !== null || Object.keys(changes).length === 0}>
          {busy && <Spinner />} Save server settings
        </Button>
      </form>
    </Panel>
  );
}

export default function SettingsPage() {
  const { data, error, mutate } = useSettings();
  return (
    <>
      <PageHeader title="Settings" />
      {error && !data ? (
        <Problem error={error} retry={() => mutate()} />
      ) : !data ? (
        <Loading rows={5} />
      ) : (
        <div className="grid max-w-3xl gap-6">
          <Credentials settings={data} />
          <Preferences settings={data} />
          <OutputFolder settings={data} />
          <Server settings={data} />
        </div>
      )}
    </>
  );
}
