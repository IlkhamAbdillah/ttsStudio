"use client";

import { Mic, ListMusic } from "lucide-react";
import Link from "next/link";
import { AudioRow } from "@/components/audio-row";
import { CapabilityList } from "@/components/capability-list";
import { CredentialNotice, Empty, Loading, PageHeader, Panel, Problem } from "@/components/common";
import { JobList } from "@/components/job-list";
import { Button } from "@/components/ui/button";
import type { Status } from "@/lib/api";
import { clock, number } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function Overview() {
  const { data, error, mutate } = useApi<Status>("/status", { poll: (d) => (d?.active_jobs.length ? 1500 : 15000) });
  return (
    <>
      <PageHeader title="Overview">
        <Button variant="outline" nativeButton={false} render={<Link href="/batch" />}>
          <ListMusic /> New batch
        </Button>
        <Button nativeButton={false} render={<Link href="/generate" />}>
          <Mic /> Generate
        </Button>
      </PageHeader>
      <CredentialNotice />
      {error && !data ? (
        <Problem error={error} retry={() => mutate()} />
      ) : !data ? (
        <Loading rows={4} />
      ) : (
        <div className="grid gap-6">
          <dl className="grid grid-cols-2 gap-x-6 gap-y-4 border-b pb-6 md:grid-cols-4">
            {[
              ["Projects", number(data.project_count), data.archived_project_count ? `${data.archived_project_count} archived` : ""],
              ["Audio in library", clock(data.usage.audio_seconds), `${number(data.usage.scenes)} files`],
              ["Voice profiles", number(data.voice_profile_count), ""],
              [
                "Tokens reported by Google",
                data.usage.tokens?.total_tokens !== undefined ? number(data.usage.tokens.total_tokens) : "Not reported",
                data.usage.tokens ? "for audio now in the library" : "",
              ],
            ].map(([label, value, note]) => (
              <div key={label}>
                <dt className="text-xs text-muted-foreground">{label}</dt>
                <dd className="mt-1 text-xl font-medium tabular-nums">{value}</dd>
                {note && <dd className="text-xs text-muted-foreground">{note}</dd>}
              </div>
            ))}
          </dl>
          <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
            <div className="grid min-w-0 gap-6">
              <section>
                <h2 className="mb-3 text-sm font-medium">Recent audio</h2>
                {data.recent_audio.length ? (
                  <div className="divide-y rounded-lg border bg-card">
                    {data.recent_audio.map((a) => (
                      <AudioRow key={a.id} audio={a} />
                    ))}
                  </div>
                ) : (
                  <Empty title="No audio yet">Generate a line, or run a batch manifest to voice a whole script.</Empty>
                )}
              </section>
              {data.recent_jobs.length > 0 && (
                <section>
                  <h2 className="mb-3 text-sm font-medium">Recent jobs</h2>
                  <JobList jobs={data.recent_jobs} />
                </section>
              )}
            </div>
            <Panel title="Google TTS">
              <CapabilityList />
            </Panel>
          </div>
        </div>
      )}
    </>
  );
}
