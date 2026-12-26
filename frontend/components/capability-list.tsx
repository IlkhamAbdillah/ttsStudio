"use client";

import { Loading, Problem, StatusBadge } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { useCapabilities } from "@/lib/hooks";

const FEATURES: Record<string, string> = {
  speech_generation: "Speech generation",
  native_two_speaker_dialogue: "Two-speaker dialogue",
  voice_catalogue: "Voice catalogue",
  voice_design: "Voice design",
};

export function CapabilityList() {
  const { data, error, isLoading } = useCapabilities();
  if (error) return <Problem error={error} />;
  if (isLoading || !data) return <Loading rows={2} />;
  return (
    <ul className="grid gap-3 text-sm">
      {[...Object.entries(data.models), ...Object.entries(data.features)].map(([key, check]) => (
        <li key={key} className="grid gap-0.5">
          <div className="flex items-center justify-between gap-3">
            <span className="flex items-center gap-2">
              {FEATURES[key] ?? <code className="font-mono text-xs">{key}</code>}
              {check.preview && <Badge variant="outline">Preview</Badge>}
            </span>
            <StatusBadge status={check.status} />
          </div>
          {data.connected && <p className="text-xs text-muted-foreground">{check.detail}</p>}
        </li>
      ))}
    </ul>
  );
}
