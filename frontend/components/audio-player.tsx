"use client";

import { Pause, Play } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { cn } from "cn";
import { Button } from "@/components/ui/button";
import { clock } from "@/lib/format";

const BARS = 120;
const peaksCache = new Map<string, number[]>();
let playing: HTMLAudioElement | null = null; // only one player sounds at a time
export const stopOtherPlayer = () => playing?.pause();

async function loadPeaks(src: string): Promise<number[]> {
  const cached = peaksCache.get(src);
  if (cached) return cached;
  const response = await fetch(src);
  if (!response.ok) throw new Error("The audio file could not be loaded.");
  const context = new OfflineAudioContext(1, 1, 24000);
  const channel = (await context.decodeAudioData(await response.arrayBuffer())).getChannelData(0);
  const size = Math.max(1, Math.floor(channel.length / BARS));
  const peaks = Array.from({ length: BARS }, (_, bar) => {
    let peak = 0;
    for (let i = bar * size; i < Math.min(channel.length, (bar + 1) * size); i++) peak = Math.max(peak, Math.abs(channel[i]));
    return peak;
  });
  const top = Math.max(...peaks, 0.01);
  const scaled = peaks.map((p) => p / top);
  peaksCache.set(src, scaled);
  return scaled;
}

/** `version` changes when a file is regenerated under the same id. */
export function AudioPlayer({ src, version, label, duration, className, autoPlay }: { src: string; version?: string; label: string; duration?: number; className?: string; autoPlay?: boolean }) {
  const url = version ? `${src}${src.includes("?") ? "&" : "?"}v=${encodeURIComponent(version)}` : src;
  const box = useRef<HTMLDivElement>(null);
  const audio = useRef<HTMLAudioElement>(null);
  const [peaks, setPeaks] = useState<number[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [active, setActive] = useState(false);
  const [time, setTime] = useState(0);
  const [length, setLength] = useState(duration ?? 0);

  // Waveforms are decoded only for players that are actually on screen.
  useEffect(() => {
    let live = true;
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      observer.disconnect();
      loadPeaks(url).then(
        (p) => live && setPeaks(p),
        () => live && setFailed(true),
      );
    });
    if (box.current) observer.observe(box.current);
    return () => {
      live = false;
      observer.disconnect();
    };
  }, [url]);

  const toggle = () => {
    const el = audio.current;
    if (!el) return;
    if (el.paused) el.play().catch(() => setFailed(true));
    else el.pause();
  };
  const seek = (to: number) => {
    if (!audio.current || !length) return;
    audio.current.currentTime = Math.min(length, Math.max(0, to));
    setTime(audio.current.currentTime);
  };
  const progress = length ? time / length : 0;

  return (
    <div ref={box} className={cn("flex min-w-0 items-center gap-3", className)}>
      <audio
        ref={audio}
        src={url}
        preload="none"
        autoPlay={autoPlay}
        onPlay={(e) => {
          if (playing && playing !== e.currentTarget) playing.pause();
          playing = e.currentTarget;
          setActive(true);
        }}
        onPause={() => setActive(false)}
        onEnded={() => {
          setActive(false);
          setTime(0);
        }}
        onTimeUpdate={(e) => setTime(e.currentTarget.currentTime)}
        onLoadedMetadata={(e) => Number.isFinite(e.currentTarget.duration) && setLength(e.currentTarget.duration)}
        onError={() => setFailed(true)}
      />
      <Button size="icon" variant="secondary" className="shrink-0 rounded-full" onClick={toggle} disabled={failed} aria-label={`${active ? "Pause" : "Play"} ${label}`}>
        {active ? <Pause /> : <Play />}
      </Button>
      {failed ? (
        <p className="text-xs text-destructive">This audio file cannot be played. It may have been moved or deleted.</p>
      ) : (
        <>
          <div
            role="slider"
            tabIndex={0}
            aria-label={`Position in ${label}`}
            aria-valuemin={0}
            aria-valuemax={Math.round(length)}
            aria-valuenow={Math.round(time)}
            aria-valuetext={`${clock(time)} of ${clock(length)}`}
            onClick={(e) => {
              const rect = e.currentTarget.getBoundingClientRect();
              seek(((e.clientX - rect.left) / rect.width) * length);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowRight") seek(time + 2);
              else if (e.key === "ArrowLeft") seek(time - 2);
              else if (e.key === "Home") seek(0);
              else return;
              e.preventDefault();
            }}
            className="h-10 min-w-0 flex-1 cursor-pointer rounded focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          >
            <svg viewBox={`0 0 ${BARS * 3} 40`} preserveAspectRatio="none" className="size-full" aria-hidden>
              {(peaks ?? Array<number>(BARS).fill(0.04)).map((p, i) => (
                <rect key={i} x={i * 3} width={2} y={20 - Math.max(1, p * 18)} height={Math.max(2, p * 36)} className={i / BARS < progress ? "fill-primary" : "fill-muted-foreground/45"} />
              ))}
            </svg>
          </div>
          <span className="shrink-0 font-mono text-xs text-muted-foreground tabular-nums">
            {time > 0 ? `${clock(time)} / ` : ""}
            {clock(length)}
          </span>
        </>
      )}
    </div>
  );
}
