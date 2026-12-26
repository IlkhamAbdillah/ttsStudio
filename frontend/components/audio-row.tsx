"use client";

import { Download, FileMusic, Info, Pencil, Scissors, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { AudioPlayer } from "@/components/audio-player";
import { Confirm, Field, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { api, fileUrl, type Audio } from "@/lib/api";
import { bytes, clock, languageName, timestamp, when } from "@/lib/format";
import { refresh, useAction, useApi } from "@/lib/hooks";

const changed = () => refresh("/audio", "/projects", "/status");

function Details({ audio, onClose }: { audio: Audio; onClose: () => void }) {
  const { data: check } = useApi<{ valid: boolean; problems: string[] }>(`/audio/${audio.id}/verify`);
  const rows: [string, React.ReactNode][] = [
    ["Integrity", check ? (check.valid ? "File matches its metadata" : check.problems.join(" ")) : "Checking…"],
    ["Project and scene", `${audio.project_id} / ${audio.scene_id}`],
    ...(audio.edit
      ? ([
          ["Edited from", audio.edit.source],
          [
            "Edit",
            `${timestamp(audio.edit.start_seconds)} to ${timestamp(audio.edit.end_seconds)}, fade in ${audio.edit.fade_in_seconds} s, fade out ${audio.edit.fade_out_seconds} s, volume ${audio.edit.volume_percent}%`,
          ],
        ] as [string, React.ReactNode][])
      : []),
    ["Language", audio.language ? languageName(audio.language) : "None"],
    ["Voice", audio.dialogue ? [...new Set(audio.dialogue.map((d) => d.speaker))].join(", ") : audio.provider_voice_id ? `${audio.voice_profile?.name ?? "Google voice"} (${audio.provider_voice_id})` : "None"],
    ["Model", audio.model ?? "None"],
    ["Style sent", audio.effective_style || "None"],
    ["Format", `${audio.encoding}, ${audio.sample_rate} Hz, ${audio.channels === 1 ? "mono" : `${audio.channels} channels`}`],
    ["Length and size", `${audio.duration_seconds.toFixed(2)} s, ${bytes(audio.file_size_bytes)}`],
    [audio.edit ? "Edited" : "Generated", new Date(audio.generated_at).toLocaleString("en-US")],
    ["Audio file", <code key="p">{audio.output_path}</code>],
    ["Metadata file", <code key="m">{audio.metadata_path}</code>],
    ["SHA-256", <code key="s">{audio.sha256}</code>],
  ];
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85dvh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{audio.filename}</DialogTitle>
          <DialogDescription className="whitespace-pre-wrap">{audio.transcript || "No transcript"}</DialogDescription>
        </DialogHeader>
        <dl className="grid gap-2.5">
          {rows.map(([k, v]) => (
            <div key={k} className="grid gap-0.5 sm:grid-cols-[9rem_minmax(0,1fr)] sm:gap-3">
              <dt className="text-muted-foreground">{k}</dt>
              <dd className="break-all [&_code]:font-mono [&_code]:text-xs">{v}</dd>
            </div>
          ))}
        </dl>
      </DialogContent>
    </Dialog>
  );
}

function Rename({ audio, onClose }: { audio: Audio; onClose: () => void }) {
  const [name, setName] = useState(audio.filename.replace(/\.wav$/i, ""));
  const { busy, run } = useAction();
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form
          className="grid gap-4"
          onSubmit={async (e) => {
            e.preventDefault();
            const ok = await run("rename", () => api(`/audio/${audio.id}`, { method: "PATCH", body: { filename: `${name.trim()}.wav` } }), "Renamed");
            if (ok) {
              changed();
              onClose();
            }
          }}
        >
          <DialogHeader>
            <DialogTitle>Rename audio</DialogTitle>
            <DialogDescription>The scene keeps its id; only the file name changes.</DialogDescription>
          </DialogHeader>
          <Field label="File name" hint=".wav is added for you.">
            <Input value={name} onChange={(e) => setName(e.target.value)} required maxLength={100} />
          </Field>
          <DialogFooter>
            <Button type="submit" disabled={busy !== null || !name.trim()}>
              {busy && <Spinner />} Rename
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function AudioRow({ audio, autoPlay }: { audio: Audio; autoPlay?: boolean }) {
  const [dialog, setDialog] = useState<"info" | "rename" | "delete" | null>(null);
  const { busy, run } = useAction();
  const close = () => setDialog(null);
  const downloadMp3 = () =>
    run("mp3", async () => {
      if (!audio.mp3_path) await api(`/audio/${audio.id}/export`, { body: {} });
      window.location.assign(fileUrl(audio.id, "mp3", true));
      changed();
    });
  return (
    <article className="grid gap-2 p-4" aria-label={audio.filename}>
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1 basis-60">
          <p className="line-clamp-2 text-sm">{audio.transcript || audio.filename}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {[
              audio.filename,
              audio.project_id,
              audio.language && languageName(audio.language),
              audio.voice_profile?.name ?? audio.provider_voice_id ?? (audio.dialogue && "Dialogue"),
              audio.edit && `Edited from ${audio.edit.source}`,
              when(audio.generated_at),
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
        <div className="flex gap-1">
          <Button size="icon-sm" variant="ghost" aria-label="Show details" title="Details" onClick={() => setDialog("info")}>
            <Info />
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label="Download WAV" title="Download WAV" nativeButton={false} render={<a href={fileUrl(audio.id, "wav", true)} />}>
            <Download />
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label="Download MP3" title="Download MP3" disabled={busy === "mp3"} onClick={downloadMp3}>
            {busy === "mp3" ? <Spinner /> : <FileMusic />}
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label="Edit audio" title="Edit audio" nativeButton={false} render={<Link href={`/editor?source=${encodeURIComponent(audio.id)}`} />}>
            <Scissors />
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label="Rename" title="Rename" onClick={() => setDialog("rename")}>
            <Pencil />
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label="Delete" title="Delete" onClick={() => setDialog("delete")}>
            <Trash2 />
          </Button>
        </div>
      </div>
      {audio.file_exists ? (
        <AudioPlayer src={fileUrl(audio.id)} version={audio.generated_at} label={audio.filename} duration={audio.duration_seconds} autoPlay={autoPlay} />
      ) : (
        <p className="text-xs text-destructive">The audio file is missing from disk. {audio.edit ? "Edit it again" : "Generate the scene again"} to restore it.</p>
      )}
      {dialog === "info" && <Details audio={audio} onClose={close} />}
      {dialog === "rename" && <Rename audio={audio} onClose={close} />}
      <Confirm
        open={dialog === "delete"}
        title={`Delete ${audio.filename}?`}
        description={`This removes ${clock(audio.duration_seconds)} of audio, its metadata and any MP3 copy. It cannot be undone.`}
        action="Delete audio"
        busy={busy === "delete"}
        onClose={close}
        onConfirm={async () => {
          const ok = await run("delete", () => api(`/audio/${audio.id}`, { method: "DELETE" }), "Audio deleted");
          close();
          if (ok) changed();
        }}
      />
    </article>
  );
}
