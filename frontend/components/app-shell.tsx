"use client";

import { AudioLines, FolderKanban, History, LayoutDashboard, Library, ListMusic, Menu, Mic, Music, Scissors, Settings, Sparkles, Users, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { cn } from "cn";
import { useCapabilities } from "@/lib/hooks";

const NAV = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/generate", label: "Generate", icon: Mic },
  { href: "/batch", label: "Batch", icon: ListMusic },
  { href: "/voices", label: "Voices", icon: Users },
  { href: "/projects", label: "Projects", icon: FolderKanban },
  { href: "/library", label: "Audio library", icon: Library },
  { href: "/sfx", label: "Sound effects", icon: Sparkles },
  { href: "/music", label: "Background music", icon: Music },
  { href: "/editor", label: "Audio editor", icon: Scissors },
  { href: "/history", label: "History", icon: History },
  { href: "/settings", label: "Settings", icon: Settings },
];

function Connection() {
  const { data, error } = useCapabilities();
  const [tone, text] = error
    ? ["bg-destructive", "Server not responding"]
    : !data
      ? ["bg-muted-foreground", "Checking Google…"]
      : data.connected
        ? ["bg-success", "Google connected"]
        : data.credentials.configured
          ? ["bg-destructive", "Google not connected"]
          : ["bg-primary", "Credentials needed"];
  return (
    <Link href="/settings" className="flex items-center gap-2 rounded-md px-3 py-2 text-xs text-sidebar-foreground hover:bg-sidebar-accent">
      <span className={cn("size-2 shrink-0 rounded-full", tone)} aria-hidden />
      <span role="status">{text}</span>
    </Link>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  return (
    <div className="min-h-dvh md:pl-56">
      <a href="#main" className="sr-only z-50 rounded bg-primary px-3 py-2 text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2">
        Skip to content
      </a>
      <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b bg-background px-4 md:hidden">
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls="sidebar" aria-label="Menu" className="-ml-2 rounded-md p-2 hover:bg-accent">
          {open ? <X className="size-5" /> : <Menu className="size-5" />}
        </button>
        <span className="font-medium">AI Voice Studio</span>
      </header>
      {open && <div className="fixed inset-0 top-14 z-30 bg-black/60 md:hidden" onClick={() => setOpen(false)} aria-hidden />}
      <aside
        id="sidebar"
        className={cn(
          "fixed top-14 bottom-0 left-0 z-40 flex w-56 flex-col border-r bg-sidebar p-3 md:top-0 md:visible md:translate-x-0",
          open ? "visible" : "invisible -translate-x-full",
        )}
      >
        <div className="hidden items-center gap-2.5 px-3 pt-2 pb-6 md:flex">
          <AudioLines className="size-5 text-primary" aria-hidden />
          <span className="text-sm font-semibold tracking-tight">AI Voice Studio</span>
        </div>
        <nav aria-label="Main" className="flex flex-1 flex-col gap-0.5 overflow-y-auto">
          {NAV.map(({ href, label, icon: Icon }) => {
            const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                onClick={() => setOpen(false)}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center gap-3 rounded-md px-3 py-2 text-sm text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
                  active && "bg-sidebar-accent font-medium text-sidebar-accent-foreground",
                )}
              >
                <Icon className={cn("size-4", active && "text-primary")} aria-hidden />
                {label}
              </Link>
            );
          })}
        </nav>
        <Connection />
      </aside>
      <main id="main" className="mx-auto max-w-6xl px-4 py-6 md:px-8 md:py-8">
        {children}
      </main>
    </div>
  );
}
