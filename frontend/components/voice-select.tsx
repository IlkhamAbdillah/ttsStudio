"use client";

import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from "@/components/ui/native-select";
import type { Voice } from "@/lib/api";
import { useProviderVoices, useVoices } from "@/lib/hooks";

const base = (tag: string) => tag.split("-")[0];
export const speaks = (voice: Voice, language: string) =>
  [voice.language, ...voice.additional_languages].some((l) => base(l) === base(language));

/** Profiles for this language first, then Google's own voices as `google:<id>`. */
export function VoiceSelect({ id, value, onChange, language, label }: { id?: string; value: string; onChange: (value: string) => void; language: string; label?: string }) {
  const { data: profiles } = useVoices();
  const { data: provider } = useProviderVoices();
  const all = profiles?.voices ?? [];
  const usable = all.filter((v) => speaks(v, language));
  const others = all.filter((v) => !speaks(v, language));
  const google = (provider?.voices ?? []).filter((v) => v.kind === "prebuilt");
  return (
    <NativeSelect id={id} aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
      <NativeSelectOption value="">Choose a voice…</NativeSelectOption>
      {usable.length > 0 && (
        <NativeSelectOptGroup label="Your voices">
          {usable.map((v) => (
            <NativeSelectOption key={v.id} value={v.id}>
              {v.favorite ? "★ " : ""}
              {v.name}
            </NativeSelectOption>
          ))}
        </NativeSelectOptGroup>
      )}
      <NativeSelectOptGroup label="Google voices">
        {google.map((v) => (
          <NativeSelectOption key={v.id} value={`google:${v.id}`}>
            {v.name}
            {v.description ? `, ${v.description.slice(0, 60)}` : ""}
          </NativeSelectOption>
        ))}
      </NativeSelectOptGroup>
      {others.length > 0 && (
        <NativeSelectOptGroup label="Not set up for this language">
          {others.map((v) => (
            <NativeSelectOption key={v.id} value={v.id} disabled>
              {v.name}
            </NativeSelectOption>
          ))}
        </NativeSelectOptGroup>
      )}
    </NativeSelect>
  );
}
