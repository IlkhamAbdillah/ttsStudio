"use client";

import { useState } from "react";
import { Field, Problem, Spinner } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { api, type Pace, type Voice } from "@/lib/api";
import { LANGUAGES } from "@/lib/format";
import { refresh, useProviderVoices } from "@/lib/hooks";

export type VoiceDialog = { mode: "create"; providerVoice?: string } | { mode: "edit"; voice: Voice } | { mode: "design" };

export function VoiceForm({ dialog, onClose }: { dialog: VoiceDialog; onClose: () => void }) {
  const voice = dialog.mode === "edit" ? dialog.voice : null;
  const { data: provider } = useProviderVoices();
  const [form, setForm] = useState({
    name: voice?.name ?? "",
    provider_voice_id: voice?.provider_voice_id ?? (dialog.mode === "create" ? (dialog.providerVoice ?? "") : ""),
    language: voice?.language ?? "en-US",
    additional_languages: voice?.additional_languages ?? [],
    accent: voice?.accent ?? "",
    character_description: voice?.character_description ?? "",
    default_style: voice?.default_style ?? "",
    default_pace: voice?.default_pace ?? ("normal" as Pace),
    tags: voice?.tags.join(", ") ?? "",
  });
  const [design, setDesign] = useState({ prompt: "", gender: "", base_voice: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const set = (patch: Partial<typeof form>) => setForm({ ...form, ...patch });
  const designing = dialog.mode === "design";

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const { provider_voice_id, tags, ...rest } = form;
    const common = { ...rest, name: rest.name.trim(), tags: tags.split(",").map((t) => t.trim()).filter(Boolean) };
    try {
      if (designing) {
        await api("/voices/design", {
          body: { ...common, prompt: design.prompt, ...(design.gender ? { gender: design.gender } : {}), ...(design.base_voice ? { base_voice: design.base_voice } : {}) },
        });
      } else {
        await api(voice ? `/voices/${voice.id}` : "/voices", { method: voice ? "PATCH" : "POST", body: { ...common, provider_voice_id } });
      }
      refresh("/voices", "/provider-voices", "/status");
      onClose();
    } catch (problem) {
      setError(problem);
      setBusy(false);
    }
  };

  const google = (
    <>
      <NativeSelectOption value="">{designing ? "None, start from the description" : "Choose…"}</NativeSelectOption>
      {provider?.voices.map((v) => (
        <NativeSelectOption key={v.id} value={v.id}>
          {v.name}
          {v.description ? `, ${v.description.slice(0, 60)}` : ""}
        </NativeSelectOption>
      ))}
    </>
  );
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl">
        <form onSubmit={submit} className="grid gap-4">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              {designing ? "Design a voice" : voice ? `Edit ${voice.name}` : "New voice profile"}
              {designing && <Badge variant="outline">Preview</Badge>}
            </DialogTitle>
            <DialogDescription>
              {designing
                ? "Google creates a new voice from your description and stores it in your account. This uses quota."
                : "A profile fixes who is speaking. Emotion and pace can still change for each scene."}
            </DialogDescription>
          </DialogHeader>
          <Field label="Name">
            <Input value={form.name} onChange={(e) => set({ name: e.target.value })} required maxLength={200} autoFocus />
          </Field>
          {designing ? (
            <>
              <Field label="Voice description" hint="Age, timbre, accent and personality. At least 10 characters.">
                <Textarea value={design.prompt} onChange={(e) => setDesign({ ...design, prompt: e.target.value })} required minLength={10} maxLength={2000} placeholder="A calm Indonesian teacher in her forties with a clear, warm alto voice." />
              </Field>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Gender">
                  <NativeSelect value={design.gender} onChange={(e) => setDesign({ ...design, gender: e.target.value })}>
                    <NativeSelectOption value="">Not specified</NativeSelectOption>
                    <NativeSelectOption value="female">Female</NativeSelectOption>
                    <NativeSelectOption value="male">Male</NativeSelectOption>
                    <NativeSelectOption value="neutral">Neutral</NativeSelectOption>
                  </NativeSelect>
                </Field>
                <Field label="Base voice">
                  <NativeSelect value={design.base_voice} onChange={(e) => setDesign({ ...design, base_voice: e.target.value })}>
                    {google}
                  </NativeSelect>
                </Field>
              </div>
            </>
          ) : (
            <Field label="Google voice" hint={provider?.source === "documentation" ? "Showing the documented voices. Connect Google to see the full catalogue." : undefined}>
              <NativeSelect value={form.provider_voice_id} onChange={(e) => set({ provider_voice_id: e.target.value })} required>
                {google}
              </NativeSelect>
            </Field>
          )}
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Main language">
              <NativeSelect value={form.language} onChange={(e) => set({ language: e.target.value, additional_languages: form.additional_languages.filter((l) => l !== e.target.value) })}>
                {LANGUAGES.map((l) => (
                  <NativeSelectOption key={l.code} value={l.code}>
                    {l.name}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Accent" hint="For your reference. Google fixes the accent by voice.">
              <Input value={form.accent} maxLength={200} onChange={(e) => set({ accent: e.target.value })} />
            </Field>
          </div>
          <fieldset className="grid gap-2">
            <legend className="mb-1 text-sm font-medium">Also use this voice for</legend>
            <div className="flex flex-wrap gap-x-5 gap-y-2">
              {LANGUAGES.filter((l) => l.code !== form.language).map((l) => (
                <Label key={l.code} className="flex items-center gap-2 font-normal">
                  <Checkbox
                    checked={form.additional_languages.includes(l.code)}
                    onCheckedChange={(on) => set({ additional_languages: on ? [...form.additional_languages, l.code] : form.additional_languages.filter((x) => x !== l.code) })}
                  />
                  {l.name}
                </Label>
              ))}
            </div>
          </fieldset>
          <Field label="Character" hint="Who this voice is. Kept with the audio's metadata, not sent to Google.">
            <Textarea value={form.character_description} maxLength={2000} onChange={(e) => set({ character_description: e.target.value })} />
          </Field>
          <Field label="Default style" hint="Used when a scene gives no style of its own.">
            <Input value={form.default_style} maxLength={1000} onChange={(e) => set({ default_style: e.target.value })} />
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Default pace">
              <NativeSelect value={form.default_pace} onChange={(e) => set({ default_pace: e.target.value as Pace })}>
                <NativeSelectOption value="slow">Slow</NativeSelectOption>
                <NativeSelectOption value="normal">Normal</NativeSelectOption>
                <NativeSelectOption value="fast">Fast</NativeSelectOption>
              </NativeSelect>
            </Field>
            <Field label="Tags" hint="Separate with commas.">
              <Input value={form.tags} onChange={(e) => set({ tags: e.target.value })} />
            </Field>
          </div>
          {error !== null && <Problem error={error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              {busy && <Spinner />} {designing ? "Create voice" : voice ? "Save changes" : "Create profile"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
