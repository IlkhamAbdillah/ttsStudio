"use client";

import { FileUp, Play } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { Confirm, CredentialNotice, Field, Loading, PageHeader, Panel, Problem, Spinner } from "@/components/common";
import { JobView } from "@/components/job-view";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError, query, type Job } from "@/lib/api";
import { refresh, useAction, useApi, useCapabilities, useJob } from "@/lib/hooks";

type Plan = { scene_count: number; scenes: { scene_id: string; action: "generate" | "reuse" | "needs_overwrite"; output_filename: string }[] };
const ACTIONS = { generate: "Will generate", reuse: "Already done", needs_overwrite: "Changed, needs overwrite" };
const EXAMPLE = {
  project_id: "science-education",
  default_language: "en-US",
  scenes: [
    { id: "scene_001", text: "Welcome to our science lesson!", language: "en-US", voice_id: "professor_alex", style: "Warm, curious, educational documentary narration" },
    { id: "scene_002", text: "Tahukah kamu bagaimana alam semesta terbentuk?", language: "id-ID", voice_id: "narrator_indonesia", style: "Friendly, enthusiastic, clear Indonesian narration" },
  ],
};
const pretty = (value: unknown) => JSON.stringify(value, null, 2);

function parse(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch (error) {
    throw new ApiError({ code: "invalid_json", message: `The manifest is not valid JSON: ${(error as Error).message}`, retryable: false });
  }
}

function Batch() {
  const params = useSearchParams();
  const [project, script] = [params.get("project"), params.get("script")];
  const { data: loaded, error: loadError } = useApi<unknown>(
    project && script ? `/projects/${project}/scripts/${encodeURIComponent(script)}/manifest${query({ voice_id: params.get("voice"), language: params.get("language") })}` : null,
  );
  const { data: capabilities } = useCapabilities();
  const { busy, run } = useAction();
  const file = useRef<HTMLInputElement>(null);
  const [edited, setEdited] = useState<string | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [problem, setProblem] = useState<unknown>(null);
  const [createProject, setCreateProject] = useState(true);
  const [overwrite, setOverwrite] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [confirming, setConfirming] = useState(false);
  const { data: job } = useJob(jobId);
  const results = useRef<HTMLElement>(null);

  const text = edited ?? (loaded ? pretty(loaded) : "");
  const edit = (value: string) => {
    setEdited(value);
    setPlan(null);
    setProblem(null);
  };
  useEffect(() => {
    if (jobId) results.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [jobId]);

  const attempt = (name: string, task: () => Promise<void>) =>
    run(name, async () => {
      setProblem(null);
      try {
        await task();
      } catch (error) {
        setProblem(error); // shown next to the editor, with every invalid scene listed
      }
    });
  const check = () => attempt("check", async () => setPlan(await api<Plan>("/batches/validate", { body: parse(text) })));
  const start = (options: { overwrite: boolean; scene_ids?: string[] }) =>
    attempt("start", async () => {
      const made = await api<Job>("/batches", { body: { manifest: parse(text), create_project: createProject, ...options } });
      setSelected([]);
      setPlan(null);
      setJobId(made.id);
      refresh("/projects", "/jobs", "/status");
    });
  const running = job ? job.status === "running" || job.status === "queued" : false;

  return (
    <>
      <PageHeader title="Batch" description="Generate every scene of a script. Finished scenes are kept when others fail, and running the same manifest again only generates what is missing.">
        <input
          ref={file}
          type="file"
          accept=".json,application/json"
          className="hidden"
          aria-label="Manifest file"
          onChange={async (e) => {
            const picked = e.target.files?.[0];
            e.target.value = "";
            if (!picked) return;
            if (picked.size > 3_000_000) return setProblem(new Error("The file is larger than 3 MB."));
            edit(await picked.text());
          }}
        />
        <Button variant="outline" onClick={() => file.current?.click()}>
          <FileUp /> Open JSON file
        </Button>
        <Button variant="outline" onClick={() => edit(pretty(EXAMPLE))}>
          Load example
        </Button>
      </PageHeader>
      <CredentialNotice />
      <div className="grid gap-6">
        <div className="grid gap-3">
          {loadError && <Problem error={loadError} />}
          <Field label="Batch manifest" hint="JSON with project_id, defaults and scenes. Scripts can also be imported from a project page.">
            <Textarea
              value={text}
              onChange={(e) => edit(e.target.value)}
              spellCheck={false}
              className="field-sizing-fixed h-80 resize-y font-mono text-xs leading-relaxed"
              placeholder={pretty(EXAMPLE)}
            />
          </Field>
          {problem !== null && <Problem error={problem} />}
          <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
            <Button size="lg" disabled={!text.trim() || busy !== null || running || !capabilities?.connected} onClick={() => start({ overwrite })}>
              {busy === "start" ? <Spinner /> : <Play />} Generate batch
            </Button>
            <Button size="lg" variant="outline" disabled={!text.trim() || busy !== null} onClick={check}>
              {busy === "check" && <Spinner />} Check without generating
            </Button>
            <Label className="flex items-center gap-2 font-normal">
              <Switch checked={createProject} onCheckedChange={setCreateProject} /> Create the project if it is missing
            </Label>
            <Label className="flex items-center gap-2 font-normal">
              <Switch checked={overwrite} onCheckedChange={setOverwrite} /> Overwrite existing audio
            </Label>
          </div>
        </div>

        {plan && (
          <Panel title={`Manifest is valid: ${plan.scene_count} ${plan.scene_count === 1 ? "scene" : "scenes"}`}>
            <ul className="grid gap-2 text-sm">
              {plan.scenes.map((s) => (
                <li key={s.scene_id} className="flex flex-wrap items-center gap-3">
                  <span className="font-mono text-xs">{s.output_filename}</span>
                  <Badge variant="outline" className={s.action === "needs_overwrite" ? "border-primary/40 text-primary" : "text-muted-foreground"}>
                    {ACTIONS[s.action]}
                  </Badge>
                </li>
              ))}
            </ul>
          </Panel>
        )}

        {jobId && (
          <section ref={results} className="scroll-mt-20">
            <div className="mb-3 flex min-h-7 flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-medium">Results</h2>
              {selected.length > 0 && (
                <Button size="sm" variant="outline" disabled={running || busy !== null} onClick={() => setConfirming(true)}>
                  Regenerate {selected.length} selected
                </Button>
              )}
            </div>
            <JobView key={jobId} id={jobId} selected={selected} onSelect={setSelected} />
          </section>
        )}
      </div>
      <Confirm
        open={confirming}
        title={`Regenerate ${selected.length} ${selected.length === 1 ? "scene" : "scenes"}?`}
        description="New audio replaces the current files, using the manifest as it is now in the editor. The old audio stays if a generation fails."
        action="Regenerate"
        onClose={() => setConfirming(false)}
        onConfirm={() => {
          setConfirming(false);
          start({ overwrite: true, scene_ids: selected });
        }}
      />
    </>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Loading />}>
      <Batch />
    </Suspense>
  );
}
