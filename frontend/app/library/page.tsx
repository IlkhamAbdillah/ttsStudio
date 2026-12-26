"use client";

import { useDeferredValue, useState } from "react";
import { AudioRow } from "@/components/audio-row";
import { Empty, Loading, PageHeader, Problem } from "@/components/common";
import { Pager } from "@/components/pager";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { query, type AudioPage } from "@/lib/api";
import { LANGUAGES } from "@/lib/format";
import { useApi, useProjects, useVoices } from "@/lib/hooks";

const PAGE = 20;

export default function LibraryPage() {
  const [filter, setFilter] = useState({ search: "", project_id: "", language: "", voice_id: "" });
  const [offset, setOffset] = useState(0);
  const applied = useDeferredValue(filter);
  const { data, error, mutate } = useApi<AudioPage>(`/audio${query({ ...applied, limit: PAGE, offset })}`);
  const { data: projects } = useProjects(true);
  const { data: voices } = useVoices();
  const set = (patch: Partial<typeof filter>) => {
    setFilter({ ...filter, ...patch });
    setOffset(0);
  };
  const filtered = Object.values(filter).some(Boolean);
  return (
    <>
      <PageHeader title="Audio library" description="All generated audio, across projects." />
      <div className="mb-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Input type="search" aria-label="Search audio" placeholder="Search text, scene or file name" value={filter.search} onChange={(e) => set({ search: e.target.value })} />
        <NativeSelect aria-label="Project" value={filter.project_id} onChange={(e) => set({ project_id: e.target.value })}>
          <NativeSelectOption value="">All projects</NativeSelectOption>
          {projects?.projects.map((p) => (
            <NativeSelectOption key={p.id} value={p.id}>
              {p.name}
            </NativeSelectOption>
          ))}
        </NativeSelect>
        <NativeSelect aria-label="Language" value={filter.language} onChange={(e) => set({ language: e.target.value })}>
          <NativeSelectOption value="">All languages</NativeSelectOption>
          {LANGUAGES.map((l) => (
            <NativeSelectOption key={l.code} value={l.code}>
              {l.name}
            </NativeSelectOption>
          ))}
        </NativeSelect>
        <NativeSelect aria-label="Voice" value={filter.voice_id} onChange={(e) => set({ voice_id: e.target.value })}>
          <NativeSelectOption value="">All voices</NativeSelectOption>
          {voices?.voices.map((v) => (
            <NativeSelectOption key={v.id} value={v.id}>
              {v.name}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
      {error && !data ? (
        <Problem error={error} retry={() => mutate()} />
      ) : !data ? (
        <Loading rows={5} />
      ) : data.items.length ? (
        <>
          <div className="divide-y rounded-lg border bg-card">
            {data.items.map((a) => (
              <AudioRow key={a.id} audio={a} />
            ))}
          </div>
          <Pager total={data.total} offset={offset} size={PAGE} onChange={setOffset} />
        </>
      ) : (
        <Empty title={filtered ? "Nothing matches these filters" : "The library is empty"}>{filtered ? null : "Audio you generate appears here."}</Empty>
      )}
    </>
  );
}
