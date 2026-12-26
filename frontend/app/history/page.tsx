"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Empty, Loading, PageHeader, Problem } from "@/components/common";
import { JobList } from "@/components/job-list";
import { JobView } from "@/components/job-view";
import { Pager } from "@/components/pager";
import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { isActive, query, type JobSummary } from "@/lib/api";
import { useApi } from "@/lib/hooks";

const PAGE = 25;

function History() {
  const job = useSearchParams().get("job");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, error, mutate } = useApi<{ total: number; items: JobSummary[] }>(job ? null : `/jobs${query({ status, limit: PAGE, offset })}`, {
    poll: (d) => (d?.items.some((j) => isActive(j.status)) ? 1500 : 0),
  });
  if (job) {
    return (
      <>
        <PageHeader title="Job" description={job}>
          <Button variant="outline" nativeButton={false} render={<Link href="/history" />}>
            <ArrowLeft /> All jobs
          </Button>
        </PageHeader>
        <JobView key={job} id={job} />
      </>
    );
  }
  return (
    <>
      <PageHeader title="History" description="Every generation job, including failed ones you can retry.">
        <NativeSelect
          aria-label="Filter by status"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setOffset(0);
          }}
        >
          <NativeSelectOption value="">All statuses</NativeSelectOption>
          {["running", "completed", "partial", "failed", "cancelled", "interrupted"].map((s) => (
            <NativeSelectOption key={s} value={s}>
              {s[0].toUpperCase() + s.slice(1)}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </PageHeader>
      {error && !data ? (
        <Problem error={error} retry={() => mutate()} />
      ) : !data ? (
        <Loading />
      ) : data.items.length ? (
        <>
          <JobList jobs={data.items} />
          <Pager total={data.total} offset={offset} size={PAGE} onChange={setOffset} />
        </>
      ) : (
        <Empty title={status ? "No jobs with this status" : "No jobs yet"} />
      )}
    </>
  );
}


export default function Page() {
  return (
    <Suspense fallback={<Loading />}>
      <History />
    </Suspense>
  );
}
