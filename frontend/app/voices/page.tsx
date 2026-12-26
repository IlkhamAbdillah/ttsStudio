"use client";

import { Copy, Pencil, Play, Plus, Sparkles, Star, Trash2 } from "lucide-react";
import { useState } from "react";
import { cn } from "cn";
import { AudioPlayer } from "@/components/audio-player";
import { Confirm, CredentialNotice, Empty, Loading, PageHeader, Problem, Spinner } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { VoiceForm, type VoiceDialog } from "@/components/voice-form";
import { speaks } from "@/components/voice-select";
import { api, sampleUrl, type Voice } from "@/lib/api";
import { LANGUAGES, languageName } from "@/lib/format";
import { refresh, useAction, useCapabilities, useProviderVoices, useVoices } from "@/lib/hooks";

const SHOWN = 60;

function PreviewButton({ voiceId, name, sample }: { voiceId: string; name: string; sample?: string }) {
  const { data: capabilities } = useCapabilities();
  const { busy, run } = useAction();
  const [url, setUrl] = useState<string | null>(null);
  if (url) return <AudioPlayer src={url} label={name} autoPlay className="w-full" />;
  const disabled = !sample && !capabilities?.connected;
  return (
    <Button
      size="sm"
      variant="outline"
      disabled={disabled || busy !== null}
      title={disabled ? "Connect Google in Settings to hear previews" : sample ? undefined : "Generates a short line, which uses a little quota the first time"}
      onClick={() =>
        run("preview", async () => {
          setUrl(sample ?? (await api<{ url: string }>("/previews", { body: { voice_id: voiceId } })).url);
        })
      }
    >
      {busy ? <Spinner /> : <Play />} Preview<span className="sr-only"> {name}</span>
    </Button>
  );
}

function ProfileCard({ voice, onEdit }: { voice: Voice; onEdit: () => void }) {
  const { busy, run } = useAction();
  const [deleting, setDeleting] = useState(false);
  const [remote, setRemote] = useState(false);
  const done = () => refresh("/voices", "/status", "/provider-voices");
  return (
    <article aria-label={voice.name} className="flex flex-col gap-3 rounded-lg border bg-card p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="truncate font-medium">{voice.name}</h2>
          <p className="truncate font-mono text-xs text-muted-foreground">{voice.id}</p>
        </div>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-pressed={voice.favorite}
          aria-label={`Favorite ${voice.name}`}
          onClick={() => run("favorite", () => api(`/voices/${voice.id}`, { method: "PATCH", body: { favorite: !voice.favorite } })).then(done)}
        >
          <Star className={cn(voice.favorite && "fill-primary text-primary")} />
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        {[voice.language, ...voice.additional_languages].map(languageName).join(", ")} · Google voice {voice.kind === "designed" ? "designed by you" : voice.provider_voice_id}
        {voice.accent && ` · ${voice.accent}`}
      </p>
      {voice.character_description && <p className="line-clamp-3 text-sm">{voice.character_description}</p>}
      {voice.default_style && <p className="line-clamp-2 text-sm text-muted-foreground">{voice.default_style}</p>}
      {voice.tags.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {voice.tags.map((t) => (
            <Badge key={t} variant="secondary">
              {t}
            </Badge>
          ))}
        </div>
      )}
      <div className="mt-auto flex flex-wrap items-center gap-1 pt-1">
        <PreviewButton key={voice.provider_voice_id + voice.default_style + voice.default_pace} voiceId={voice.id} name={voice.name} sample={voice.has_sample ? sampleUrl(voice.id) : undefined} />
        <div className="ml-auto flex">
          <Button size="icon-sm" variant="ghost" aria-label={`Edit ${voice.name}`} title="Edit" onClick={onEdit}>
            <Pencil />
          </Button>
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={`Duplicate ${voice.name}`}
            title="Duplicate"
            disabled={busy !== null}
            onClick={() => run("copy", () => api(`/voices/${voice.id}/duplicate`, { body: {} }), "Voice duplicated").then(done)}
          >
            <Copy />
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label={`Delete ${voice.name}`} title="Delete" onClick={() => setDeleting(true)}>
            <Trash2 />
          </Button>
        </div>
      </div>
      <Confirm
        open={deleting}
        title={`Delete ${voice.name}?`}
        description="Audio already made with this voice is kept. Manifests that name this voice will stop working."
        action="Delete voice"
        busy={busy === "delete"}
        onClose={() => setDeleting(false)}
        onConfirm={async () => {
          const ok = await run("delete", () => api(`/voices/${voice.id}?delete_provider_voice=${remote}`, { method: "DELETE" }), "Voice deleted");
          setDeleting(false);
          if (ok) done();
        }}
      >
        {voice.kind === "designed" && (
          <Label className="flex items-center gap-2 font-normal">
            <Checkbox checked={remote} onCheckedChange={(on) => setRemote(on === true)} /> Also delete the voice from my Google account
          </Label>
        )}
      </Confirm>
    </article>
  );
}

export default function Voices() {
  const { data, error, mutate } = useVoices();
  const { data: provider, error: providerError } = useProviderVoices();
  const { data: capabilities } = useCapabilities();
  const [dialog, setDialog] = useState<VoiceDialog | null>(null);
  const [search, setSearch] = useState("");
  const [language, setLanguage] = useState("");
  const [tag, setTag] = useState("");
  const [shown, setShown] = useState(SHOWN);

  const needle = search.trim().toLowerCase();
  const tags = [...new Set(data?.voices.flatMap((v) => v.tags))].sort();
  const profiles = data?.voices.filter(
    (v) =>
      (!language || speaks(v, language)) &&
      (!tag || v.tags.includes(tag)) &&
      `${v.id} ${v.name} ${v.provider_voice_id} ${v.character_description} ${v.tags.join(" ")}`.toLowerCase().includes(needle),
  );
  const catalogue = provider?.voices.filter((v) => `${v.id} ${v.name} ${v.description} ${v.accent ?? ""} ${v.gender ?? ""} ${v.language ?? ""}`.toLowerCase().includes(needle)) ?? [];
  const design = capabilities?.features.voice_design;
  const designBlocked = !design ? "Checking whether your credentials support this" : design.status === "unavailable" ? design.detail : null;

  return (
    <>
      <PageHeader title="Voices" description="Profiles keep a character's voice the same from scene to scene. Each generation still sounds slightly different.">
        <span title={designBlocked ?? undefined}>
          <Button variant="outline" disabled={designBlocked !== null} aria-describedby={designBlocked ? "design-blocked" : undefined} onClick={() => setDialog({ mode: "design" })}>
            <Sparkles /> Design voice <Badge variant="outline">Preview</Badge>
          </Button>
        </span>
        <Button onClick={() => setDialog({ mode: "create" })}>
          <Plus /> New profile
        </Button>
      </PageHeader>
      {designBlocked && design && (
        <p id="design-blocked" className="-mt-3 mb-5 text-xs text-muted-foreground">
          Voice design is off: {designBlocked}
        </p>
      )}
      <CredentialNotice />
      <Tabs defaultValue="profiles" className="gap-4">
        <div className="flex flex-wrap items-center gap-2">
          <TabsList>
            <TabsTrigger value="profiles">Your profiles</TabsTrigger>
            <TabsTrigger value="google">Google voices</TabsTrigger>
          </TabsList>
          <Input type="search" aria-label="Search voices" placeholder="Search voices" className="w-full sm:ml-auto sm:w-56" value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
        <TabsContent value="profiles" className="grid gap-4">
          <div className="flex flex-wrap gap-2">
            <div>
              <NativeSelect aria-label="Language" value={language} onChange={(e) => setLanguage(e.target.value)}>
                <NativeSelectOption value="">All languages</NativeSelectOption>
                {LANGUAGES.map((l) => (
                  <NativeSelectOption key={l.code} value={l.code}>
                    {l.name}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </div>
            {tags.length > 0 && (
              <div>
                <NativeSelect aria-label="Tag" value={tag} onChange={(e) => setTag(e.target.value)}>
                  <NativeSelectOption value="">All tags</NativeSelectOption>
                  {tags.map((t) => (
                    <NativeSelectOption key={t} value={t}>
                      {t}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </div>
            )}
          </div>
          {error && !data ? (
            <Problem error={error} retry={() => mutate()} />
          ) : !profiles ? (
            <Loading />
          ) : profiles.length ? (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {profiles.map((v) => (
                <ProfileCard key={v.id} voice={v} onEdit={() => setDialog({ mode: "edit", voice: v })} />
              ))}
            </div>
          ) : (
            <Empty title="No matching profiles">Create a profile from any Google voice.</Empty>
          )}
        </TabsContent>
        <TabsContent value="google" className="grid gap-3">
          {providerError && <Problem error={providerError} />}
          {provider?.warning && <p className="text-sm text-muted-foreground">{provider.warning}</p>}
          {!provider ? (
            <Loading />
          ) : (
            <>
              <ul className="divide-y rounded-lg border bg-card">
                {catalogue.slice(0, shown).map((v) => (
                  <li key={v.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
                    <div className="min-w-0 flex-1 basis-56">
                      <p className="text-sm font-medium">{v.name}</p>
                      <p className="text-xs text-muted-foreground">{[v.description, v.gender, v.accent, v.language].filter(Boolean).join(" · ")}</p>
                    </div>
                    <div className="flex max-w-full flex-wrap gap-2">
                      <PreviewButton voiceId={`google:${v.id}`} name={v.name} />
                      <Button size="sm" variant="secondary" onClick={() => setDialog({ mode: "create", providerVoice: v.id })}>
                        Create profile<span className="sr-only"> from {v.name}</span>
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
              {catalogue.length === 0 && <Empty title="No matching voices" />}
              {catalogue.length > shown && (
                <Button variant="outline" onClick={() => setShown(shown + SHOWN)}>
                  Show more ({catalogue.length - shown} left)
                </Button>
              )}
            </>
          )}
        </TabsContent>
      </Tabs>
      {dialog && <VoiceForm dialog={dialog} onClose={() => setDialog(null)} />}
    </>
  );
}
