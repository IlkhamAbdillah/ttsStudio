"use client";

import Link from "next/link";
import { StatusBadge } from "@/components/common";
import type { JobSummary } from "@/lib/api";
import { when } from "@/lib/format";

export function JobList({ jobs }: { jobs: JobSummary[] }) {
  return (
    <ul className="divide-y rounded-lg border bg-card">
      {jobs.map((job) => {
        const good = job.counts.succeeded + job.counts.skipped;
        return (
          <li key={job.id}>
            <Link href={`/history?job=${job.id}`} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3 text-sm hover:bg-accent/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none">
              <StatusBadge status={job.status} />
              <span className="font-medium">{job.project_id}</span>
              <span className="text-muted-foreground">
                {job.kind === "single" ? "Single line" : `${good} of ${job.total} scenes`}
              </span>
              <span className="ml-auto text-xs text-muted-foreground">{when(job.created_at)}</span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
