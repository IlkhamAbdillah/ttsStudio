"use client";

import { CircleAlert, LoaderCircle } from "lucide-react";
import Link from "next/link";
import { cloneElement, useEffect, useId, useState, type ReactElement, type ReactNode } from "react";
import { cn } from "cn";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { problemOf, type CheckStatus, type JobStatus, type SceneStatus } from "@/lib/api";
import { useCapabilities } from "@/lib/hooks";

export function PageHeader({ title, description, children }: { title: string; description?: string; children?: ReactNode }) {
  useEffect(() => {
    document.title = `${title} · AI Voice Studio`;
  }, [title]);
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-1 max-w-prose text-sm text-muted-foreground">{description}</p>}
      </div>
      {children && <div className="flex flex-wrap gap-2">{children}</div>}
    </div>
  );
}

export function Panel({ title, action, children, className }: { title?: string; action?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cn("rounded-lg border bg-card p-4 md:p-5", className)}>
      {title && (
        <div className="mb-4 flex items-center justify-between gap-3">
          <h2 className="text-sm font-medium">{title}</h2>
          {action}
        </div>
      )}
      {children}
    </section>
  );
}

export function Field({ label, hint, error, children, className }: { label: string; hint?: ReactNode; error?: string; children: ReactElement<{ id?: string }>; className?: string }) {
  const id = useId();
  return (
    <div className={cn("grid content-start gap-1.5", className)}>
      <Label htmlFor={id}>{label}</Label>
      {cloneElement(children, { id })}
      {error ? <p className="text-xs text-destructive">{error}</p> : hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

export function Problem({ error, retry }: { error: unknown; retry?: () => void }) {
  const problem = problemOf(error);
  const details = [
    ...(Array.isArray(problem.details?.scenes) ? problem.details.scenes.map((s) => `${s.scene_id}: ${s.message}`) : []),
    ...(problem.details?.errors ?? []).map((e) => `${e.field || "input"}: ${e.problem}`),
  ];
  return (
    <div role="alert" className="flex gap-3 rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm">
      <CircleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden />
      <div className="min-w-0 flex-1 break-words">
        <p>{problem.message}</p>
        {details.length > 0 && (
          <ul className="mt-1 list-disc pl-4 text-muted-foreground">
            {details.slice(0, 20).map((d) => (
              <li key={d}>{d}</li>
            ))}
          </ul>
        )}
        {problem.hint && <p className="mt-1 text-muted-foreground">{problem.hint}</p>}
      </div>
      {retry && (
        <Button size="sm" variant="outline" onClick={retry}>
          Try again
        </Button>
      )}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed p-8 text-center">
      <p className="text-sm font-medium">{title}</p>
      {children && <div className="mx-auto mt-1 max-w-md text-sm text-muted-foreground">{children}</div>}
    </div>
  );
}

export const Loading = ({ rows = 3 }: { rows?: number }) => (
  <div className="grid gap-3" aria-busy="true" aria-label="Loading">
    {Array.from({ length: rows }, (_, i) => (
      <Skeleton key={i} className="h-16" />
    ))}
  </div>
);

export const Spinner = () => <LoaderCircle className="size-4 animate-spin" aria-hidden />;

const TONES = {
  good: "border-success/30 bg-success/10 text-success",
  busy: "border-info/30 bg-info/10 text-info",
  warn: "border-primary/30 bg-primary/10 text-primary",
  bad: "border-destructive/30 bg-destructive/10 text-destructive",
  quiet: "border-border bg-muted text-muted-foreground",
};
const STATUS: Record<JobStatus | SceneStatus | CheckStatus, [keyof typeof TONES, string]> = {
  queued: ["busy", "Queued"],
  running: ["busy", "Generating"],
  completed: ["good", "Completed"],
  succeeded: ["good", "Done"],
  skipped: ["good", "Reused"],
  partial: ["warn", "Partly failed"],
  interrupted: ["warn", "Interrupted"],
  cancelled: ["quiet", "Cancelled"],
  pending: ["quiet", "Waiting"],
  failed: ["bad", "Failed"],
  verified: ["good", "Verified"],
  documented: ["warn", "Not tested yet"],
  unavailable: ["bad", "Unavailable"],
  unknown: ["quiet", "Unknown"],
};

export function StatusBadge({ status }: { status: keyof typeof STATUS }) {
  const [tone, label] = STATUS[status];
  return (
    <Badge variant="outline" className={TONES[tone]}>
      {label}
    </Badge>
  );
}

/** Shown wherever generation is offered while Google cannot be used. */
export function CredentialNotice() {
  const { data } = useCapabilities();
  if (!data || data.connected) return null;
  return (
    <div role="status" className="mb-6 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-primary/30 bg-primary/10 p-3 text-sm">
      <p>
        {data.credentials.configured
          ? `Google did not accept the connection: ${data.error?.message ?? "unknown reason"}`
          : "Add Google credentials to generate audio. Everything else works without them."}
      </p>
      <Button size="sm" nativeButton={false} render={<Link href="/settings" />}>
        Open settings
      </Button>
    </div>
  );
}

export function Confirm({
  open,
  title,
  description,
  action,
  typed,
  busy,
  onConfirm,
  onClose,
  children,
}: {
  open: boolean;
  title: string;
  description: string;
  action: string;
  /** Text the user has to type before the action is enabled. */
  typed?: string;
  busy?: boolean;
  onConfirm: () => void;
  onClose: () => void;
  children?: ReactNode;
}) {
  const [text, setText] = useState("");
  const close = () => {
    setText("");
    onClose();
  };
  return (
    <AlertDialog open={open} onOpenChange={(next) => !next && close()}>
      <AlertDialogContent className="data-[size=default]:sm:max-w-md">
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{description}</AlertDialogDescription>
        </AlertDialogHeader>
        {children}
        {typed && (
          <Field label={`Type ${typed} to confirm`}>
            <Input value={text} onChange={(e) => setText(e.target.value)} autoComplete="off" />
          </Field>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <Button
            variant="destructive"
            disabled={busy || (typed !== undefined && text !== typed)}
            onClick={() => {
              setText("");
              onConfirm();
            }}
          >
            {busy && <Spinner />}
            {action}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
