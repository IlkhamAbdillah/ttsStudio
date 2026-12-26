"use client";

import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import useSWR, { mutate } from "swr";
import { api, isActive, problemOf, type Capabilities, type Job, type Project, type ProviderVoices, type Settings, type Voice } from "./api";

/** `poll` gives the refetch interval for the latest data; 0 stops polling until the data changes. */
export function useApi<T>(path: string | null, options: { poll?: (data?: T) => number } = {}) {
  const swr = useSWR<T>(path, (key: string) => api<T>(key), { keepPreviousData: true, shouldRetryOnError: false });
  const { data, mutate: refetch } = swr;
  // SWR's own refreshInterval callback does not start again once it has returned 0.
  const interval = path && options.poll ? options.poll(data) : 0;
  useEffect(() => {
    if (!interval) return;
    const timer = setInterval(() => void refetch(), interval);
    return () => clearInterval(timer);
  }, [interval, refetch]);
  return swr;
}

export const useCapabilities = () => useApi<Capabilities>("/capabilities");
export const useSettings = () => useApi<Settings>("/settings");
export const useVoices = () => useApi<{ voices: Voice[] }>("/voices");
export const useProviderVoices = () => useApi<ProviderVoices>("/provider-voices");
export const useProjects = (archived = false) => useApi<{ projects: Project[] }>(`/projects?include_archived=${archived}`);
export const useJob = (id: string | null) =>
  useApi<Job>(id ? `/jobs/${id}` : null, { poll: (job) => (!job || isActive(job.status) ? 600 : 0) });

/** Refetch everything whose path starts with one of these prefixes. */
export const refresh = (...prefixes: string[]) =>
  mutate((key) => typeof key === "string" && prefixes.some((p) => key.startsWith(p)), undefined, { revalidate: true, populateCache: false });

/** Runs a mutation, tracking the busy state and reporting failures as a toast. */
export function useAction() {
  const [busy, setBusy] = useState<string | null>(null);
  const run = useCallback(async <T,>(name: string, task: () => Promise<T>, success?: string): Promise<T | undefined> => {
    setBusy(name);
    try {
      const result = await task();
      if (success) toast.success(success);
      return result;
    } catch (error) {
      const problem = problemOf(error);
      toast.error(problem.message, { description: problem.hint, duration: 8000 });
      return undefined;
    } finally {
      setBusy(null);
    }
  }, []);
  return { busy, run };
}
