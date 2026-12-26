"use client";

import { Plus, Trash2 } from "lucide-react";
import { useRef, useState } from "react";
import { AudioPlayer } from "@/components/audio-player";
import { AudioRow } from "@/components/audio-row";
import { CredentialNotice, Empty, Field, Loading, PageHeader, Panel, Problem, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { VoiceSelect } from "@/components/voice-select";
import { api, ApiError, isActive, type Audio, type Job, type Pace } from "@/lib/api";
import { LANGUAGES } from "@/lib/format";
import { refresh, useAction, useApi, useCapabilities, useJob, useProjects, useSettings } from "@/lib/hooks";

const MAX = 8000;
const TAGS = ["<short pause>", "<long pause>", "<breath>", "<sigh>", "<laugh>", "<gasp>"];
type Turn = { key: number; speaker: string; voice_id: string; text: string; style: string };

function Take({ jobId, current, onReplace, replacing }: { jobId: string; current: boolean; onReplace: (sceneId: string) => void; replacing: boolean }) {
  const { data: job, error } = useJob(jobId);
  const scene = job?.scenes[0];
  const { data: audio } = useApi<Audio>(scene?.audio_id ? `/audio/${scene.audio_id}` : null);
  if (error && !job) return <Problem error={error} />;
  if (!job || !scene || isActive(job.status)) {
    return (
      <p role="status" className="flex items-center gap-2 p-4 text-sm text-muted-foreground">
        <Spinner /> Generating. {scene && scene.attempts > 1 ? `Attempt ${scene.attempts}.` : "Longer text takes longer."}
      </p>
    );
  }
  if (scene.error) {
    return (
      <div className="p-4">
        <Problem error={new ApiError(scene.error)} />
      </div>
    );
  }
  if (!audio) return <p className="p-4 text-sm text-muted-foreground">This take was replaced or deleted.</p>;
  return (
    <div>
      <AudioRow audio={audio} />
      {current && (
        <div className="px-4 pb-4">
          <Button size="sm" variant="outline" disabled={replacing} onClick={() => onReplace(scene.scene_id)}>
            Regenerate and replace this take
          </Button>
        </div>
      )}
    </div>
  );
}

export default function Generate() {
  const { data: settings } = useSettings();
  const { data: projects } = useProjects();
  const { data: capabilities } = useCapabilities();
  const { busy, run } = useAction();
  const editor = useRef<HTMLTextAreaElement>(null);
  const nextKey = useRef(3);

  const [mode, setMode] = useState<"narration" | "dialogue">("narration");
  const [text, setText] = useState("");
  const [turns, setTurns] = useState<Turn[]>([
    { key: 1, speaker: "Speaker 1", voice_id: "", text: "", style: "" },
    { key: 2, speaker: "Speaker 2", voice_id: "", text: "", style: "" },
  ]);
  const [chosen, setChosen] = useState<{ language?: string; voice?: string; model?: string; project?: string }>({});
  const [style, setStyle] = useState("");
  const [pace, setPace] = useState<Pace | "">("");
  const [filename, setFilename] = useState("");
  const [preview, setPreview] = useState<{ url: string; id: string; duration: number } | null>(null);
  const [takes, setTakes] = useState<string[]>([]);

  if (!settings) return <Loading rows={4} />;
  const language = chosen.language ?? settings.preferences.default_language;
  const voice = chosen.voice ?? settings.preferences.default_voice_id ?? "";
  const model = chosen.model ?? settings.preferences.default_model;
  const project = chosen.project ?? "default";
  const dialogue = mode === "dialogue";
  const length = dialogue ? turns.reduce((n, t) => n + t.text.length, 0) : text.length;
  const speakers = new Set(turns.map((t) => t.speaker.trim())).size;

  const missing = !capabilities?.connected
    ? "Connect Google in Settings first."
    : length > MAX
      ? "The text is too long for one request. Split it into scenes with Batch."
      : dialogue
        ? turns.some((t) => !t.text.trim() || !t.voice_id || !t.speaker.trim())
          ? "Every line needs a speaker, a voice and text."
          : null
        : !text.trim()
          ? "Write some text first."
          : !voice
            ? "Choose a voice."
            : null;

  const insert = (tag: string) => {
    const el = editor.current;
    if (!el) return;
    const [from, to] = [el.selectionStart, el.selectionEnd];
    const spaced = `${from > 0 && !/\s$/.test(text.slice(0, from)) ? " " : ""}${tag} `;
    setText(text.slice(0, from) + spaced + text.slice(to));
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(from + spaced.length, from + spaced.length);
    });
  };

  const performance = { language, model, ...(style.trim() ? { style: style.trim() } : {}), ...(pace ? { pace } : {}) };
  const generate = (replace?: string) =>
    run(replace ? "replace" : "generate", async () => {
      const job = await api<Job>("/generate", {
        body: {
          ...performance,
          project_id: project,
          ...(dialogue
            ? { dialogue: turns.map((t) => ({ speaker: t.speaker.trim(), voice_id: t.voice_id, text: t.text.trim(), ...(t.style.trim() ? { style: t.style.trim() } : {}) })) }
            : { text: text.trim(), voice_id: voice }),
          ...(replace ? { scene_id: replace, overwrite: true } : {}),
          ...(filename.trim() ? { output_filename: `${filename.trim().replace(/\.wav$/i, "")}.wav` } : {}),
        },
      });
      setTakes((old) => [job.id, ...(replace ? old.slice(1) : old)]);
      refresh("/projects", "/jobs");
    });
  const listen = () =>
    run("preview", async () => {
      const result = await api<{ url: string; preview_id: string; duration_seconds: number }>("/previews", {
        body: { ...performance, voice_id: voice, text: text.trim().slice(0, 300) },
      });
      setPreview({ url: result.url, id: result.preview_id, duration: result.duration_seconds });
      refresh("/capabilities");
    });
  const change = (key: number, patch: Partial<Turn>) =>
    setTurns(turns.map((t) => (t.key === key ? { ...t, ...patch } : patch.voice_id && t.speaker === turns.find((x) => x.key === key)?.speaker ? { ...t, voice_id: patch.voice_id } : t)));

  return (
    <>
      <PageHeader title="Generate" description="Voice one line, paragraph or dialogue. For whole scripts, use Batch." />
      <CredentialNotice />
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_19rem]">
        <div className="grid min-w-0 gap-6">
          <Tabs value={mode} onValueChange={(v) => setMode(v as typeof mode)}>
            <TabsList>
              <TabsTrigger value="narration">Narration</TabsTrigger>
              <TabsTrigger value="dialogue">Dialogue</TabsTrigger>
            </TabsList>
            <TabsContent value="narration" className="grid gap-2">
              <Textarea
                ref={editor}
                aria-label="Text to speak"
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="Write exactly what should be spoken. Put directions in the style field, not here."
                className="min-h-64 text-base leading-relaxed"
              />
              <div className="flex flex-wrap items-center gap-1.5">
                {TAGS.map((tag) => (
                  <Button key={tag} size="xs" variant="outline" onClick={() => insert(tag)} aria-label={`Insert ${tag.slice(1, -1)}`}>
                    {tag.slice(1, -1)}
                  </Button>
                ))}
                <span className={`ml-auto text-xs tabular-nums ${length > MAX ? "text-destructive" : "text-muted-foreground"}`}>
                  {length} / {MAX}
                </span>
              </div>
            </TabsContent>
            <TabsContent value="dialogue" className="grid gap-3">
              {turns.map((turn, index) => (
                <fieldset key={turn.key} className="grid gap-3 rounded-lg border bg-card p-3">
                  <legend className="sr-only">Line {index + 1}</legend>
                  <div className="flex flex-wrap gap-2">
                    <Input className="w-36" aria-label={`Speaker of line ${index + 1}`} value={turn.speaker} maxLength={40} onChange={(e) => change(turn.key, { speaker: e.target.value })} />
                    <div className="min-w-40 flex-1">
                      <VoiceSelect label={`Voice of line ${index + 1}`} language={language} value={turn.voice_id} onChange={(v) => change(turn.key, { voice_id: v })} />
                    </div>
                    <Button size="icon" variant="ghost" aria-label={`Remove line ${index + 1}`} disabled={turns.length === 1} onClick={() => setTurns(turns.filter((t) => t.key !== turn.key))}>
                      <Trash2 />
                    </Button>
                  </div>
                  <Textarea aria-label={`Text of line ${index + 1}`} value={turn.text} onChange={(e) => change(turn.key, { text: e.target.value })} />
                  <Input aria-label={`Style of line ${index + 1}`} placeholder="Style for this line (optional)" value={turn.style} maxLength={1000} onChange={(e) => change(turn.key, { style: e.target.value })} />
                </fieldset>
              ))}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    const previous = turns.at(-2) ?? turns[0];
                    setTurns([...turns, { key: nextKey.current++, speaker: previous.speaker, voice_id: previous.voice_id, text: "", style: "" }]);
                  }}
                >
                  <Plus /> Add line
                </Button>
                <p className="text-xs text-muted-foreground">
                  {speakers === 2 ? "Two speakers can share one request when both use Google's prebuilt voices." : "Generated line by line, then joined."}
                </p>
              </div>
            </TabsContent>
          </Tabs>

          <div className="flex flex-wrap items-center gap-3">
            <Button size="lg" disabled={missing !== null || busy !== null} onClick={() => generate()}>
              {busy === "generate" && <Spinner />} Generate audio
            </Button>
            {!dialogue && (
              <Button size="lg" variant="outline" disabled={missing !== null || busy !== null} onClick={listen}>
                {busy === "preview" && <Spinner />} Preview first 300 characters
              </Button>
            )}
            {missing && <p className="text-sm text-muted-foreground">{missing}</p>}
          </div>
          {preview && !dialogue && (
            <Panel title="Preview, not saved to the project">
              <AudioPlayer key={preview.id} src={preview.url} label="preview" duration={preview.duration} autoPlay />
            </Panel>
          )}
          <section>
            <h2 className="mb-3 text-sm font-medium">Takes from this session</h2>
            {takes.length ? (
              <div className="divide-y rounded-lg border bg-card">
                {takes.map((id, i) => (
                  <Take key={id} jobId={id} current={i === 0} onReplace={generate} replacing={busy !== null || missing !== null} />
                ))}
              </div>
            ) : (
              <Empty title="Nothing generated yet">Each take is saved to the project, so you can compare them.</Empty>
            )}
          </section>
        </div>

        <Panel title="Voice and delivery" className="lg:sticky lg:top-8">
          <div className="grid gap-4">
            <Field label="Language">
              <NativeSelect value={language} onChange={(e) => setChosen({ ...chosen, language: e.target.value, voice: "" })}>
                {LANGUAGES.map((l) => (
                  <NativeSelectOption key={l.code} value={l.code}>
                    {l.name}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </Field>
            {!dialogue && (
              <Field label="Voice">
                <VoiceSelect language={language} value={voice} onChange={(v) => setChosen({ ...chosen, voice: v })} />
              </Field>
            )}
            <Field label="Style" hint="Emotion and delivery. Empty uses the voice's own style.">
              <Textarea value={style} maxLength={1000} onChange={(e) => setStyle(e.target.value)} placeholder="Warm, curious, documentary narration" />
            </Field>
            <Field label="Pace" hint="Sent as part of the style; Google has no numeric speed setting.">
              <NativeSelect value={pace} onChange={(e) => setPace(e.target.value as Pace | "")}>
                <NativeSelectOption value="">Voice default</NativeSelectOption>
                <NativeSelectOption value="slow">Slow</NativeSelectOption>
                <NativeSelectOption value="normal">Normal</NativeSelectOption>
                <NativeSelectOption value="fast">Fast</NativeSelectOption>
              </NativeSelect>
            </Field>
            <Field label="Model">
              <NativeSelect value={model} onChange={(e) => setChosen({ ...chosen, model: e.target.value })}>
                {settings.configured_models.map((m) => (
                  <NativeSelectOption key={m} value={m} disabled={capabilities?.connected && capabilities.models[m]?.status === "unavailable"}>
                    {m}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Project">
              <NativeSelect value={project} onChange={(e) => setChosen({ ...chosen, project: e.target.value })}>
                {!projects?.projects.some((p) => p.id === "default") && <NativeSelectOption value="default">Default</NativeSelectOption>}
                {projects?.projects.map((p) => (
                  <NativeSelectOption key={p.id} value={p.id}>
                    {p.name}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </Field>
            <Field label="File name" hint="Optional. Made up for you when empty.">
              <Input value={filename} maxLength={100} onChange={(e) => setFilename(e.target.value)} placeholder="intro" />
            </Field>
          </div>
        </Panel>
      </div>
    </>
  );
}
