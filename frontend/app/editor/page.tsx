"use client";

import { Play, RotateCcw, Save, Square } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AudioRow } from "@/components/audio-row";
import { stopOtherPlayer } from "@/components/audio-player";
import { Confirm, Empty, Field, Loading, PageHeader, Panel, Problem, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { api, fileUrl, problemOf, query, soundUrl, type Audio, type AudioPage, type SoundKind, type Sounds } from "@/lib/api";
import { parseTimestamp, timestamp } from "@/lib/format";
import { refresh, useApi, useProjects } from "@/lib/hooks";
import { toast } from "sonner";

type Origin = "audio" | SoundKind;
type Edit = { start: number; end: number; fadeIn: number; fadeOut: number; volume: number };
const BARS = 240;
const SHORTEST = 0.05;
const round = (n: number) => Math.round(n * 1000) / 1000;

/** Loudness at a moment of the source, as the server will apply it. */
function envelope(edit: Edit, t: number) {
  if (t < edit.start || t > edit.end) return 0;
  const rise = edit.fadeIn ? Math.min(1, (t - edit.start) / edit.fadeIn) : 1;
  const fall = edit.fadeOut ? Math.min(1, (edit.end - t) / edit.fadeOut) : 1;
  return (edit.volume / 100) * rise * fall;
}

function SourcePicker({ source, onPick }: { source: string; onPick: (ref: string) => void }) {
  const fromRef: Origin = source.startsWith("sfx:") ? "sfx" : source.startsWith("music:") ? "music" : "audio";
  const [origin, setOrigin] = useState<Origin>(fromRef);
  const [project, setProject] = useState("");
  const { data: projects } = useProjects(true);
  const { data: audio } = useApi<AudioPage>(origin === "audio" ? `/audio${query({ project_id: project, limit: 200 })}` : null);
  const { data: sounds } = useApi<Sounds>(origin === "audio" ? null : `/sounds/${origin}`);
  const options =
    origin === "audio"
      ? (audio?.items ?? []).filter((a) => a.file_exists).map((a) => ({ ref: a.id, label: project ? a.filename : `${a.project_id} / ${a.filename}` }))
      : (sounds?.kind === origin ? sounds.items : []).filter((s) => s.readable).map((s) => ({ ref: s.ref, label: s.name }));
  const listed = options.some((o) => o.ref === source);
  return (
    <Panel title="Choose audio" className="mb-6">
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="From">
          <NativeSelect value={origin} onChange={(e) => setOrigin(e.target.value as Origin)}>
            <NativeSelectOption value="audio">Project audio</NativeSelectOption>
            <NativeSelectOption value="sfx">Sound effects</NativeSelectOption>
            <NativeSelectOption value="music">Background music</NativeSelectOption>
          </NativeSelect>
        </Field>
        {origin === "audio" && (
          <Field label="In project">
            <NativeSelect value={project} onChange={(e) => setProject(e.target.value)}>
              <NativeSelectOption value="">All projects</NativeSelectOption>
              {projects?.projects.map((p) => (
                <NativeSelectOption key={p.id} value={p.id}>
                  {p.name}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
        )}
        <Field label="File" className={origin === "audio" ? "" : "sm:col-span-2"}>
          <NativeSelect value={listed ? source : ""} onChange={(e) => e.target.value && onPick(e.target.value)}>
            <NativeSelectOption value="">{options.length ? "Choose a file…" : "No files here"}</NativeSelectOption>
            {options.map((o) => (
              <NativeSelectOption key={o.ref} value={o.ref}>
                {o.label}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </Field>
      </div>
    </Panel>
  );
}

function TimeField({ label, value, onChange }: { label: string; value: number; onChange: (seconds: number) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    const parsed = draft === null ? null : parseTimestamp(draft);
    if (parsed !== null) onChange(parsed);
    setDraft(null);
  };
  return (
    <Field label={label} hint="m:ss.mmm or seconds">
      <Input
        className="font-mono"
        inputMode="decimal"
        value={draft ?? timestamp(value)}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            commit();
          }
        }}
      />
    </Field>
  );
}

function NumberField({ label, value, onChange, min, max, step, hint }: { label: string; value: number; onChange: (n: number) => void; min: number; max: number; step: number; hint?: string }) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <Field label={label} hint={hint}>
      <Input
        type="number"
        min={min}
        max={max}
        step={step}
        value={draft ?? value}
        onChange={(e) => {
          setDraft(e.target.value);
          const n = e.target.valueAsNumber;
          if (Number.isFinite(n) && n >= min && n <= max) onChange(n);
        }}
        onBlur={() => setDraft(null)}
      />
    </Field>
  );
}

function Editor({ source, url, name, homeProject }: { source: string; url: string; name: string; homeProject?: string }) {
  const [buffer, setBuffer] = useState<AudioBuffer | null>(null);
  const [failure, setFailure] = useState<Error | null>(null);
  const [edit, setEdit] = useState<Edit>({ start: 0, end: 0, fadeIn: 0, fadeOut: 0, volume: 100 });
  const [head, setHead] = useState<number | null>(null);
  const player = useRef<{ context: AudioContext; frame: number } | null>(null);
  const { data: projects } = useProjects();
  const [project, setProject] = useState(homeProject ?? "");
  const [filename, setFilename] = useState(`${name.replace(/^.*\//, "").replace(/\.[^.]+$/, "").normalize("NFKD").replace(/[^A-Za-z0-9 ._-]+/g, "").replace(/^[^A-Za-z0-9]+/, "").slice(0, 80) || "audio"}_edit`);
  const [saved, setSaved] = useState<Audio | null>(null);
  const [saving, setSaving] = useState(false);
  const [asking, setAsking] = useState(false);
  const total = buffer?.duration ?? 0;

  useEffect(() => {
    let live = true;
    (async () => {
      const response = await fetch(url);
      if (!response.ok) throw new Error("The audio file could not be loaded.");
      const decoded = await new OfflineAudioContext(1, 1, 44100).decodeAudioData(await response.arrayBuffer());
      if (!live) return;
      setBuffer(decoded);
      setEdit((e) => ({ ...e, end: round(decoded.duration) }));
    })().catch((e) => live && setFailure(e instanceof Error ? e : new Error("The audio could not be decoded.")));
    return () => {
      live = false;
    };
  }, [url]);

  const peaks = useMemo(() => {
    if (!buffer) return [];
    const channels = Array.from({ length: buffer.numberOfChannels }, (_, c) => buffer.getChannelData(c));
    const size = buffer.length / BARS;
    return Array.from({ length: BARS }, (_, bar) => {
      let peak = 0;
      for (const data of channels) for (let i = Math.floor(bar * size); i < Math.min(buffer.length, (bar + 1) * size); i++) peak = Math.max(peak, Math.abs(data[i]));
      return peak;
    });
  }, [buffer]);

  const stop = useCallback(() => {
    if (!player.current) return;
    cancelAnimationFrame(player.current.frame);
    void player.current.context.close();
    player.current = null;
    setHead(null);
  }, []);
  useEffect(() => stop, [stop]);

  const change = (patch: Partial<Edit>) => {
    stop();
    setEdit((e) => ({ ...e, ...patch }));
  };
  const setStart = (t: number) => change({ start: round(Math.min(Math.max(0, t), edit.end - SHORTEST)) });
  const setEnd = (t: number) => change({ end: round(Math.max(Math.min(total, t), edit.start + SHORTEST)) });
  const length = edit.end - edit.start;
  const tooLong = edit.fadeIn + edit.fadeOut > length + 0.0005;

  const play = () => {
    if (!buffer) return;
    stop();
    stopOtherPlayer();
    const context = new AudioContext();
    const node = new AudioBufferSourceNode(context, { buffer });
    const gain = new GainNode(context, { gain: edit.fadeIn ? 0 : edit.volume / 100 });
    const begin = context.currentTime + 0.05;
    const level = edit.volume / 100;
    if (edit.fadeIn) gain.gain.setValueAtTime(0, begin).linearRampToValueAtTime(level, begin + edit.fadeIn);
    if (edit.fadeOut) gain.gain.setValueAtTime(level, begin + length - edit.fadeOut).linearRampToValueAtTime(0, begin + length);
    node.connect(gain).connect(context.destination);
    node.start(begin, edit.start, length);
    const state = { context, frame: 0 };
    player.current = state;
    node.onended = () => player.current === state && stop();
    const tick = () => {
      setHead(Math.min(edit.end, edit.start + Math.max(0, context.currentTime - begin)));
      state.frame = requestAnimationFrame(tick);
    };
    tick();
  };

  const loudest = peaks.reduce((top, p, i) => Math.max(top, p * envelope(edit, ((i + 0.5) / BARS) * total)), 0);

  const save = async (overwrite: boolean) => {
    setSaving(true);
    try {
      const made = await api<Audio>("/edits", {
        body: {
          source,
          start_seconds: edit.start,
          end_seconds: edit.end >= round(total) ? null : edit.end,
          fade_in_seconds: edit.fadeIn,
          fade_out_seconds: edit.fadeOut,
          volume_percent: edit.volume,
          project_id: project,
          filename: `${filename.trim().replace(/\.wav$/i, "")}.wav`,
          overwrite,
        },
      });
      setSaved(made);
      toast.success(`Saved to ${projects?.projects.find((p) => p.id === project)?.name ?? project}`);
      refresh("/audio", "/projects", "/status");
    } catch (e) {
      const problem = problemOf(e);
      if (problem.code === "output_exists" && !overwrite) setAsking(true);
      else toast.error(problem.message, { description: problem.hint, duration: 8000 });
    } finally {
      setSaving(false);
    }
  };

  if (failure) return <Problem error={failure} />;
  if (!buffer) return <Loading rows={3} />;
  const percent = (t: number) => `${(t / total) * 100}%`;
  return (
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_19rem]">
      <div className="grid min-w-0 gap-6">
        <Panel>
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <h2 className="min-w-0 text-sm font-medium break-all">{name}</h2>
            <span className="font-mono text-xs text-muted-foreground tabular-nums">
              Selected {timestamp(length)} of {timestamp(total)}
            </span>
          </div>
          <div className="relative">
            <svg viewBox={`0 0 ${BARS * 3} 100`} preserveAspectRatio="none" className="h-32 w-full rounded bg-muted/40" aria-hidden>
              {peaks.map((p, i) => {
                const t = ((i + 0.5) / BARS) * total;
                const inside = t >= edit.start && t <= edit.end;
                const size = Math.min(1, inside ? p * envelope(edit, t) : p);
                return <rect key={i} x={i * 3} width={2} y={50 - Math.max(0.75, size * 48)} height={Math.max(1.5, size * 96)} className={inside ? "fill-primary" : "fill-muted-foreground/30"} />;
              })}
            </svg>
            <div className="pointer-events-none absolute inset-y-0 border-x-2 border-primary" style={{ left: percent(edit.start), right: `${100 - (edit.end / total) * 100}%` }} aria-hidden />
            {head !== null && <div className="pointer-events-none absolute inset-y-0 w-0.5 bg-foreground" style={{ left: percent(head) }} aria-hidden />}
          </div>
          <div className="range-pair mt-2">
            <div className="absolute inset-x-0 top-1/2 h-1 -translate-y-1/2 rounded bg-muted" aria-hidden />
            <div className="absolute top-1/2 h-1 -translate-y-1/2 rounded bg-primary" style={{ left: percent(edit.start), right: `${100 - (edit.end / total) * 100}%` }} aria-hidden />
            <input type="range" aria-label="Start" aria-valuetext={timestamp(edit.start)} min={0} max={round(total)} step={0.001} value={edit.start} onChange={(e) => setStart(e.target.valueAsNumber)} onKeyDown={(e) => nudge(e, edit.start, setStart)} style={{ zIndex: edit.start > total / 2 ? 2 : 1 }} />
            <input type="range" aria-label="End" aria-valuetext={timestamp(edit.end)} min={0} max={round(total)} step={0.001} value={edit.end} onChange={(e) => setEnd(e.target.valueAsNumber)} onKeyDown={(e) => nudge(e, edit.end, setEnd)} style={{ zIndex: 1 }} />
          </div>
          <div className="mt-4 grid grid-cols-2 gap-4">
            <TimeField label="Start time" value={edit.start} onChange={setStart} />
            <TimeField label="End time" value={edit.end} onChange={setEnd} />
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            {head === null ? (
              <Button onClick={play} disabled={tooLong}>
                <Play /> Play selection
              </Button>
            ) : (
              <Button onClick={stop}>
                <Square /> Stop
              </Button>
            )}
            <Button variant="outline" onClick={() => change({ start: 0, end: round(total), fadeIn: 0, fadeOut: 0, volume: 100 })}>
              <RotateCcw /> Reset
            </Button>
          </div>
        </Panel>
        {saved && (
          <section>
            <h2 className="mb-3 text-sm font-medium">Last saved</h2>
            <div className="rounded-lg border bg-card">
              <AudioRow key={saved.generated_at} audio={saved} />
            </div>
          </section>
        )}
      </div>
      <div className="grid gap-6">
        <Panel title="Fade and volume">
          <div className="grid gap-4">
            <div className="grid grid-cols-2 gap-4">
              <NumberField label="Fade in" hint="Seconds, 0 is off" value={edit.fadeIn} min={0} max={3600} step={0.1} onChange={(fadeIn) => change({ fadeIn })} />
              <NumberField label="Fade out" hint="Seconds, 0 is off" value={edit.fadeOut} min={0} max={3600} step={0.1} onChange={(fadeOut) => change({ fadeOut })} />
            </div>
            {tooLong && <p className="text-xs text-destructive">The fades are longer than the selection.</p>}
            <NumberField label="Volume" hint="Percent. 100 keeps the original volume." value={edit.volume} min={1} max={400} step={1} onChange={(volume) => change({ volume })} />
            <input type="range" aria-label="Volume slider" className="w-full accent-primary" min={1} max={400} value={edit.volume} onChange={(e) => change({ volume: e.target.valueAsNumber })} />
            {loudest > 1 && <p className="text-xs text-primary">Loud parts will be distorted at this volume. Try {Math.max(1, Math.floor(edit.volume / loudest))}% or less.</p>}
          </div>
        </Panel>
        <Panel title="Save">
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              void save(false);
            }}
          >
            <Field label="Project folder" hint={projects && !projects.projects.length ? "Create a project first, on the Projects page." : undefined}>
              <NativeSelect value={project} required onChange={(e) => setProject(e.target.value)}>
                <NativeSelectOption value="">Choose a project…</NativeSelectOption>
                {projects?.projects.map((p) => (
                  <NativeSelectOption key={p.id} value={p.id}>
                    {p.name}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </Field>
            <Field label="File name" hint=".wav is added for you. The original is not changed.">
              <Input value={filename} onChange={(e) => setFilename(e.target.value)} required maxLength={100} />
            </Field>
            <Button type="submit" disabled={saving || tooLong || !project || !filename.trim()}>
              {saving ? <Spinner /> : <Save />} Save to project
            </Button>
          </form>
        </Panel>
      </div>
      <Confirm
        open={asking}
        title={`Replace ${filename.trim().replace(/\.wav$/i, "")}.wav?`}
        description="An edit with this name is already in the project."
        action="Replace"
        busy={saving}
        onClose={() => setAsking(false)}
        onConfirm={async () => {
          await save(true);
          setAsking(false);
        }}
      />
    </div>
  );
}

/** The sliders are precise to 1 ms, so arrow keys move by a useful amount instead. */
function nudge(e: React.KeyboardEvent, value: number, set: (t: number) => void) {
  const step = { ArrowLeft: -0.1, ArrowDown: -0.1, ArrowRight: 0.1, ArrowUp: 0.1, PageDown: -1, PageUp: 1 }[e.key];
  if (!step) return;
  e.preventDefault();
  set(value + step);
}

function AudioEditor({ id }: { id: string }) {
  const { data, error } = useApi<Audio>(`/audio/${id}`);
  if (error) return <Problem error={error} />;
  if (!data) return <Loading rows={3} />;
  return <Editor source={id} url={`${fileUrl(id)}&v=${encodeURIComponent(data.generated_at)}`} name={data.filename} homeProject={data.project_id} />;
}

function EditorPage() {
  const source = useSearchParams().get("source") ?? "";
  const router = useRouter();
  const [, kind, name] = source.match(/^(sfx|music):(.+)$/) ?? [];
  return (
    <>
      <PageHeader title="Audio editor" description="Cut, fade and change the volume. The result is saved as a new file." />
      <SourcePicker key={source.split(":")[0]} source={source} onPick={(ref) => router.replace(`/editor?source=${encodeURIComponent(ref)}`)} />
      {!source ? (
        <Empty title="Nothing to edit yet">Choose a file above, or select the scissors next to any audio.</Empty>
      ) : kind ? (
        <Editor key={source} source={source} url={soundUrl(kind as SoundKind, name)} name={name} />
      ) : (
        <AudioEditor key={source} id={source} />
      )}
    </>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Loading />}>
      <EditorPage />
    </Suspense>
  );
}
