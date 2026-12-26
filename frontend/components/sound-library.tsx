"use client";

import { Copy, Download, Pencil, RefreshCw, Scissors, Trash2, Upload } from "lucide-react";
import Link from "next/link";
import { useDeferredValue, useRef, useState } from "react";
import { toast } from "sonner";
import { AudioPlayer } from "@/components/audio-player";
import { Confirm, Empty, Field, Loading, PageHeader, Problem, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api, problemOf, query, soundUrl, type Sound, type SoundKind, type Sounds } from "@/lib/api";
import { bytes } from "@/lib/format";
import { refresh, useAction, useApi } from "@/lib/hooks";

const ACCEPT = ".wav,.mp3,.flac,.ogg";
const reload = () => refresh("/sounds");

function EditDetails({ sound, onClose }: { sound: Sound; onClose: () => void }) {
  const base = sound.name.split("/").pop()!;
  const suffix = base.slice(base.lastIndexOf("."));
  const [name, setName] = useState(base.slice(0, -suffix.length));
  const [description, setDescription] = useState(sound.description);
  const { busy, run } = useAction();
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <form
          className="grid gap-4"
          onSubmit={async (e) => {
            e.preventDefault();
            const body = { new_name: `${name.trim()}${suffix}`, description };
            if (await run("save", () => api(`/sounds/${sound.kind}/file${query({ name: sound.name })}`, { method: "PATCH", body }), "Saved")) {
              reload();
              onClose();
            }
          }}
        >
          <DialogHeader>
            <DialogTitle>Rename or describe</DialogTitle>
            <DialogDescription>A short description helps you and Claude find the right sound.</DialogDescription>
          </DialogHeader>
          <Field label="File name" hint={`${suffix} is added for you.`}>
            <Input value={name} onChange={(e) => setName(e.target.value)} required maxLength={150} />
          </Field>
          <Field label="Description">
            <Textarea value={description} onChange={(e) => setDescription(e.target.value)} maxLength={1000} placeholder="Soft whoosh for slide transitions" />
          </Field>
          <DialogFooter>
            <Button type="submit" disabled={busy !== null || !name.trim()}>
              {busy && <Spinner />} Save
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function SoundRow({ sound }: { sound: Sound }) {
  const [dialog, setDialog] = useState<"edit" | "delete" | null>(null);
  const { busy, run } = useAction();
  const facts = [sound.sample_rate && `${sound.sample_rate / 1000} kHz`, sound.channels && (sound.channels === 1 ? "mono" : sound.channels === 2 ? "stereo" : `${sound.channels} channels`), bytes(sound.file_size_bytes)];
  return (
    <article className="grid gap-2 p-4" aria-label={sound.name}>
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1 basis-60">
          <p className="text-sm break-words">{sound.name}</p>
          {sound.description && <p className="mt-1 text-sm break-words text-muted-foreground">{sound.description}</p>}
          <p className="mt-1 text-xs text-muted-foreground">{facts.filter(Boolean).join(" · ")}</p>
        </div>
        <div className="flex gap-1">
          <Button size="icon-sm" variant="ghost" aria-label="Edit audio" title="Edit audio" nativeButton={false} render={<Link href={`/editor?source=${encodeURIComponent(sound.ref)}`} />}>
            <Scissors />
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label="Copy path" title="Copy path" onClick={() => run("copy", () => navigator.clipboard.writeText(sound.path).then(() => true), "Path copied")}>
            <Copy />
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label="Download" title="Download" nativeButton={false} render={<a href={soundUrl(sound.kind, sound.name, true)} />}>
            <Download />
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label="Rename or describe" title="Rename or describe" onClick={() => setDialog("edit")}>
            <Pencil />
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label="Delete" title="Delete" onClick={() => setDialog("delete")}>
            <Trash2 />
          </Button>
        </div>
      </div>
      {sound.readable ? (
        <AudioPlayer src={soundUrl(sound.kind, sound.name)} version={sound.modified_at} label={sound.name} duration={sound.duration_seconds ?? undefined} />
      ) : (
        <p className="text-xs text-destructive">This file cannot be read as audio.</p>
      )}
      {dialog === "edit" && <EditDetails sound={sound} onClose={() => setDialog(null)} />}
      <Confirm
        open={dialog === "delete"}
        title={`Delete ${sound.name}?`}
        description="This deletes the file from the folder on your computer. Edits saved in projects are kept."
        action="Delete file"
        busy={busy === "delete"}
        onClose={() => setDialog(null)}
        onConfirm={async () => {
          await run("delete", () => api(`/sounds/${sound.kind}/file${query({ name: sound.name })}`, { method: "DELETE" }), "File deleted");
          setDialog(null);
          reload();
        }}
      />
    </article>
  );
}

export function SoundLibrary({ kind, title }: { kind: SoundKind; title: string }) {
  const [search, setSearch] = useState("");
  const applied = useDeferredValue(search);
  const { data, error, mutate, isValidating } = useApi<Sounds>(`/sounds/${kind}${query({ search: applied })}`);
  const [uploading, setUploading] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const upload = async (files: File[]) => {
    let added = 0;
    for (const [i, file] of files.entries()) {
      setUploading(files.length > 1 ? `Adding ${i + 1} of ${files.length}` : "Adding");
      try {
        await api(`/sounds/${kind}/file${query({ name: file.name })}`, { method: "PUT", file });
        added++;
      } catch (e) {
        const problem = problemOf(e);
        toast.error(problem.message.includes(file.name) ? problem.message : `${file.name}: ${problem.message}`, { description: problem.hint, duration: 8000 });
      }
    }
    setUploading(null);
    if (added) toast.success(added === 1 ? "File added" : `${added} files added`);
    reload();
  };

  return (
    <div
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        if (!uploading && e.dataTransfer.files.length) void upload([...e.dataTransfer.files]);
      }}
    >
      <PageHeader title={title} description="Files you can reuse in any video. Claude can find and use them too.">
        <Button variant="outline" disabled={isValidating} onClick={() => void mutate()}>
          <RefreshCw /> Refresh
        </Button>
        <Button disabled={uploading !== null} onClick={() => input.current?.click()}>
          {uploading ? <Spinner /> : <Upload />} {uploading ?? "Add files"}
        </Button>
      </PageHeader>
      <input
        ref={input}
        type="file"
        multiple
        accept={ACCEPT}
        className="hidden"
        aria-label="Audio files"
        onChange={(e) => {
          const files = [...(e.target.files ?? [])];
          e.target.value = "";
          if (files.length) void upload(files);
        }}
      />
      {error ? (
        <Problem error={error} retry={() => void mutate()} />
      ) : !data ? (
        <Loading rows={4} />
      ) : (
        <>
          <Input type="search" className="mb-3" aria-label={`Search ${title.toLowerCase()}`} placeholder="Search name or description" value={search} onChange={(e) => setSearch(e.target.value)} />
          <p className="mb-4 text-xs break-all text-muted-foreground">
            You can also copy files into <code className="font-mono">{data.display_folder}</code> and select Refresh.
          </p>
          {data.items.length ? (
            <div className="divide-y rounded-lg border bg-card">
              {data.items.map((s) => (
                <SoundRow key={s.name} sound={s} />
              ))}
            </div>
          ) : (
            <Empty title={applied ? "Nothing matches this search" : "No files yet"}>{applied ? null : "Add or drop WAV, MP3, FLAC or OGG files here."}</Empty>
          )}
        </>
      )}
    </div>
  );
}
