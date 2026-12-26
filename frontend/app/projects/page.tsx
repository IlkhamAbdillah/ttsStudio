"use client";

import { Archive, ArchiveRestore, ArrowLeft, FileUp, ListMusic, Pencil, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useRef, useState } from "react";
import { AudioRow } from "@/components/audio-row";
import { Confirm, Empty, Field, Loading, PageHeader, Panel, Problem, Spinner } from "@/components/common";
import { Pager } from "@/components/pager";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { VoiceSelect } from "@/components/voice-select";
import { api, query, type AudioPage, type Project } from "@/lib/api";
import { bytes, clock, LANGUAGES, languageName, when } from "@/lib/format";
import { refresh, useAction, useApi, useProjects } from "@/lib/hooks";

const PAGE = 50;

function ProjectForm({ project, onClose }: { project?: Project; onClose: () => void }) {
  const [form, setForm] = useState({ name: project?.name ?? "", description: project?.description ?? "", default_language: project?.default_language ?? "en-US" });
  const { busy, run } = useAction();
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <form
          className="grid gap-4"
          onSubmit={async (e) => {
            e.preventDefault();
            const ok = await run("save", () => api(project ? `/projects/${project.id}` : "/projects", { method: project ? "PATCH" : "POST", body: form }), project ? "Project saved" : "Project created");
            if (ok) {
              refresh("/projects", "/status");
              onClose();
            }
          }}
        >
          <DialogHeader>
            <DialogTitle>{project ? "Edit project" : "New project"}</DialogTitle>
            <DialogDescription>{project ? `The id ${project.id} and its folder stay the same.` : "The project id and folder name are made from the name."}</DialogDescription>
          </DialogHeader>
          <Field label="Name">
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required maxLength={200} autoFocus />
          </Field>
          <Field label="Description">
            <Textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} maxLength={2000} />
          </Field>
          <Field label="Default language">
            <NativeSelect value={form.default_language} onChange={(e) => setForm({ ...form, default_language: e.target.value })}>
              {LANGUAGES.map((l) => (
                <NativeSelectOption key={l.code} value={l.code}>
                  {l.name}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          <DialogFooter>
            <Button type="submit" disabled={busy !== null || !form.name.trim()}>
              {busy && <Spinner />} {project ? "Save" : "Create project"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Scripts({ project }: { project: Project }) {
  const { data, error, mutate } = useApi<{ scripts: { filename: string; size_bytes: number }[] }>(`/projects/${project.id}/scripts`);
  const { busy, run } = useAction();
  const router = useRouter();
  const file = useRef<HTMLInputElement>(null);
  const [voice, setVoice] = useState("");
  const [pending, setPending] = useState<{ filename: string; content: string } | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const save = (script: { filename: string; content: string }, overwrite: boolean) =>
    run("import", async () => {
      await api(`/projects/${project.id}/scripts`, { body: { ...script, overwrite } });
      await mutate();
    }, "Script imported");
  return (
    <Panel
      title="Scripts"
      action={
        <Button size="sm" variant="outline" disabled={busy !== null || project.archived} onClick={() => file.current?.click()}>
          <FileUp /> Import
        </Button>
      }
    >
      <input
        ref={file}
        type="file"
        accept=".txt,.md,.json"
        className="hidden"
        aria-label="Script file"
        onChange={async (e) => {
          const picked = e.target.files?.[0];
          e.target.value = "";
          if (!picked) return;
          const script = { filename: picked.name, content: await picked.text() };
          if (data?.scripts.some((s) => s.filename === picked.name)) setPending(script);
          else save(script, false);
        }}
      />
      {error ? (
        <Problem error={error} />
      ) : !data ? (
        <Loading rows={1} />
      ) : data.scripts.length === 0 ? (
        <p className="text-sm text-muted-foreground">Import a .txt or .md script, where each paragraph becomes a scene, or a .json batch manifest.</p>
      ) : (
        <div className="grid gap-4">
          <Field label="Voice for text scripts">
            <VoiceSelect language={project.default_language} value={voice} onChange={setVoice} />
          </Field>
          <ul className="grid gap-2">
            {data.scripts.map((s) => (
              <li key={s.filename} className="flex items-center gap-2 text-sm">
                <span className="min-w-0 flex-1 truncate" title={s.filename}>
                  {s.filename} <span className="text-xs text-muted-foreground">{bytes(s.size_bytes)}</span>
                </span>
                <Button size="sm" variant="secondary" onClick={() => router.push(`/batch${query({ project: project.id, script: s.filename, voice })}`)}>
                  <ListMusic /> Use in batch
                </Button>
                <Button size="icon-sm" variant="ghost" aria-label={`Delete ${s.filename}`} onClick={() => setDeleting(s.filename)}>
                  <Trash2 />
                </Button>
              </li>
            ))}
          </ul>
        </div>
      )}
      <Confirm
        open={pending !== null}
        title={`Replace ${pending?.filename}?`}
        description="A script with this name is already in the project."
        action="Replace script"
        onClose={() => setPending(null)}
        onConfirm={() => {
          if (pending) save(pending, true);
          setPending(null);
        }}
      />
      <Confirm
        open={deleting !== null}
        title={`Delete ${deleting}?`}
        description="Audio already generated from this script is kept."
        action="Delete script"
        onClose={() => setDeleting(null)}
        onConfirm={async () => {
          await run("delete", () => api(`/projects/${project.id}/scripts/${encodeURIComponent(deleting!)}`, { method: "DELETE" }), "Script deleted");
          setDeleting(null);
          mutate();
        }}
      />
    </Panel>
  );
}

function ProjectDetail({ id }: { id: string }) {
  const { data: project, error } = useApi<Project>(`/projects/${id}`);
  const [offset, setOffset] = useState(0);
  const { data: audio } = useApi<AudioPage>(`/audio${query({ project_id: id, order: "scene", limit: PAGE, offset })}`);
  const { busy, run } = useAction();
  const router = useRouter();
  const [dialog, setDialog] = useState<"edit" | "delete" | null>(null);
  const back = (
    <Button variant="outline" nativeButton={false} render={<Link href="/projects" />}>
      <ArrowLeft /> All projects
    </Button>
  );
  if (error) {
    return (
      <div className="grid justify-items-start gap-4">
        <Problem error={error} />
        {back}
      </div>
    );
  }
  if (!project) return <Loading rows={4} />;
  return (
    <>
      <PageHeader title={project.name} description={project.description || undefined}>
        {back}
        <Button variant="outline" onClick={() => setDialog("edit")}>
          <Pencil /> Edit
        </Button>
        <Button
          variant="outline"
          disabled={busy !== null}
          onClick={async () => {
            await run("archive", () => api(`/projects/${id}`, { method: "PATCH", body: { archived: !project.archived } }), project.archived ? "Project restored" : "Project archived");
            refresh("/projects", "/status");
          }}
        >
          {project.archived ? <ArchiveRestore /> : <Archive />} {project.archived ? "Restore" : "Archive"}
        </Button>
        <Button variant="destructive" onClick={() => setDialog("delete")}>
          <Trash2 /> Delete
        </Button>
      </PageHeader>
      <p className="mb-6 text-sm break-all text-muted-foreground">
        {project.archived && "Archived. "}
        {project.scene_count} {project.scene_count === 1 ? "scene" : "scenes"}, {clock(project.total_duration_seconds)} · {languageName(project.default_language)} ·{" "}
        <code className="font-mono text-xs">{project.path}</code>
      </p>
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_21rem]">
        <section className="min-w-0">
          <h2 className="mb-3 text-sm font-medium">Scenes in order</h2>
          {!audio ? (
            <Loading />
          ) : audio.items.length ? (
            <>
              <div className="divide-y rounded-lg border bg-card">
                {audio.items.map((a) => (
                  <AudioRow key={a.id} audio={a} />
                ))}
              </div>
              <Pager total={audio.total} offset={offset} size={PAGE} onChange={setOffset} />
            </>
          ) : (
            <Empty title="No audio yet">Import a script and use it in a batch, or choose this project on the Generate page.</Empty>
          )}
        </section>
        <Scripts project={project} />
      </div>
      {dialog === "edit" && <ProjectForm project={project} onClose={() => setDialog(null)} />}
      <Confirm
        open={dialog === "delete"}
        title={`Delete ${project.name}?`}
        description={`This permanently deletes ${project.scene_count} audio files, their metadata and all scripts of this project. Archive it instead to keep the files.`}
        action="Delete project"
        typed={project.id}
        busy={busy === "delete"}
        onClose={() => setDialog(null)}
        onConfirm={async () => {
          const ok = await run("delete", () => api(`/projects/${id}?confirm=${id}`, { method: "DELETE" }), "Project deleted");
          setDialog(null);
          if (ok) {
            router.push("/projects");
            refresh("/projects?", "/audio?", "/status");
          }
        }}
      />
    </>
  );
}

function ProjectList() {
  const [archived, setArchived] = useState(false);
  const [creating, setCreating] = useState(false);
  const { data, error, mutate } = useProjects(archived);
  return (
    <>
      <PageHeader title="Projects" description="Each project is a folder with its audio, metadata and scripts.">
        <Label className="flex items-center gap-2 font-normal">
          <Switch checked={archived} onCheckedChange={setArchived} /> Show archived
        </Label>
        <Button onClick={() => setCreating(true)}>
          <Plus /> New project
        </Button>
      </PageHeader>
      {error && !data ? (
        <Problem error={error} retry={() => mutate()} />
      ) : !data ? (
        <Loading />
      ) : data.projects.length ? (
        <ul className="divide-y rounded-lg border bg-card">
          {data.projects.map((p) => (
            <li key={p.id}>
              <Link href={`/projects?id=${p.id}`} className="flex flex-wrap items-center gap-x-6 gap-y-1 px-4 py-3.5 hover:bg-accent/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none">
                <span className="min-w-0 flex-1 basis-48">
                  <span className="flex items-center gap-2 text-sm font-medium">
                    <span className="truncate">{p.name}</span> {p.archived && <Badge variant="secondary">Archived</Badge>}
                  </span>
                  <span className="block truncate text-xs text-muted-foreground">{p.description || p.id}</span>
                </span>
                <span className="text-sm text-muted-foreground tabular-nums">
                  {p.scene_count} {p.scene_count === 1 ? "scene" : "scenes"}, {clock(p.total_duration_seconds)}
                </span>
                <span className="w-24 text-right text-xs text-muted-foreground">{when(p.updated_at)}</span>
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <Empty title="No projects yet">Create one for each video or course.</Empty>
      )}
      {creating && <ProjectForm onClose={() => setCreating(false)} />}
    </>
  );
}

function Projects() {
  const id = useSearchParams().get("id");
  return id ? <ProjectDetail key={id} id={id} /> : <ProjectList />;
}

export default function Page() {
  return (
    <Suspense fallback={<Loading />}>
      <Projects />
    </Suspense>
  );
}
