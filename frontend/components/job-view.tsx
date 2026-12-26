"use client";

import { RotateCcw, Square } from "lucide-react";
import { useEffect, useRef } from "react";
import { AudioPlayer } from "@/components/audio-player";
import { Loading, Problem, Spinner, StatusBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Progress } from "@/components/ui/progress";
import { api, ApiError, fileUrl, isActive, type Job } from "@/lib/api";
import { refresh, useAction, useJob } from "@/lib/hooks";

export function JobView({ id, selected, onSelect }: { id: string; selected?: string[]; onSelect?: (ids: string[]) => void }) {
  const { data: job, error, mutate } = useJob(id);
  const { busy, run } = useAction();
  const active = job ? isActive(job.status) : false;
  const was = useRef(active);
  useEffect(() => {
    if (was.current && !active) refresh("/audio", "/projects", "/status", "/jobs", "/capabilities");
    was.current = active;
  }, [active]);

  if (error && !job) return <Problem error={error} retry={() => mutate()} />;
  if (!job) return <Loading />;
  const done = job.total - job.counts.pending - job.counts.running;
  const act = (action: "cancel" | "resume") => run(action, async () => mutate(await api<Job>(`/jobs/${id}/${action}`, { method: "POST" })));

  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <StatusBadge status={job.status} />
        <span className="text-sm text-muted-foreground" role="status">
          {job.cancel_requested && active ? "Stopping after the scenes in progress. " : ""}
          {done} of {job.total} {job.total === 1 ? "scene" : "scenes"} finished
          {job.counts.failed > 0 && `, ${job.counts.failed} failed`}
        </span>
        <div className="ml-auto flex gap-2">
          {active && (
            <Button size="sm" variant="outline" disabled={busy !== null || job.cancel_requested} onClick={() => act("cancel")}>
              <Square /> Stop
            </Button>
          )}
          {job.resumable && (
            <Button size="sm" disabled={busy !== null} onClick={() => act("resume")}>
              {busy === "resume" ? <Spinner /> : <RotateCcw />} Retry unfinished scenes
            </Button>
          )}
        </div>
      </div>
      <Progress value={(done / job.total) * 100} aria-label="Batch progress" />
      <ul className="divide-y rounded-lg border">
        {job.scenes.map((scene) => (
          <li key={scene.scene_id} className="grid gap-2 p-3">
            <div className="flex items-center gap-3">
              {onSelect && selected && (
                <Checkbox
                  aria-label={`Select ${scene.scene_id}`}
                  checked={selected.includes(scene.scene_id)}
                  onCheckedChange={(on) => onSelect(on ? [...selected, scene.scene_id] : selected.filter((s) => s !== scene.scene_id))}
                />
              )}
              <span className="font-mono text-xs">{scene.scene_id}</span>
              <StatusBadge status={scene.status} />
              {scene.attempts > 1 && <span className="text-xs text-muted-foreground">{scene.attempts} attempts</span>}
            </div>
            <p className="line-clamp-2 text-sm text-muted-foreground">{scene.text}</p>
            {scene.error && <Problem error={new ApiError(scene.error)} />}
            {scene.audio_id && <AudioPlayer src={fileUrl(scene.audio_id)} version={`${job.id}-${job.finished_at ?? ""}`} label={scene.scene_id} duration={scene.duration_seconds ?? undefined} />}
          </li>
        ))}
      </ul>
    </div>
  );
}
