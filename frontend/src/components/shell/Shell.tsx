"use client";

import { ChevronsLeft, ChevronsRight, Search, Sparkles } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { type ReactNode, Suspense, useEffect } from "react";

import { QuestionPanel } from "@/components/qa/QuestionPanel";
import { Kbd } from "@/components/ui/primitives";
import { useUi } from "@/lib/store";
import { cn } from "@/lib/utils";

import { AlertBell } from "./AlertBell";
import { CommandPalette } from "./CommandPalette";
import { NAV } from "./nav";

function useShortcuts() {
  const router = useRouter();
  const { toggleQuestion, setPaletteOpen, toggleSidebar } = useUi();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      const typing = (e.target as HTMLElement | null)?.closest("input, textarea, select, [contenteditable]");
      if (mod && e.key.toLowerCase() === "j") {
        e.preventDefault();
        toggleQuestion();
      } else if (mod && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen(true);
      } else if (!typing && e.altKey && /^[0-9]$/.test(e.key)) {
        e.preventDefault();
        const item = NAV.find((n) => n.key === e.key);
        if (item) router.push(item.href);
      } else if (!typing && e.key === "[") {
        toggleSidebar();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [router, toggleQuestion, setPaletteOpen, toggleSidebar]);
}

export function Shell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const collapsed = useUi((s) => s.sidebarCollapsed);
  const toggleSidebar = useUi((s) => s.toggleSidebar);
  const toggleQuestion = useUi((s) => s.toggleQuestion);
  const setPaletteOpen = useUi((s) => s.setPaletteOpen);
  useShortcuts();

  return (
    <div className="flex h-dvh overflow-hidden">
      <nav
        className={cn(
          "flex shrink-0 flex-col gap-1 border-r border-line bg-surface-solid/70 p-2 backdrop-blur transition-[width]",
          collapsed ? "w-14" : "w-56",
        )}
        aria-label="Navigation principale"
      >
        <div className="mb-2 flex items-center gap-2 px-1.5 py-1">
          <span className="grid size-7 place-items-center rounded-lg border border-line-strong font-mono text-xs text-cyan">
            MS
          </span>
          {!collapsed && (
            <span className="leading-tight">
              <span className="block text-xs font-semibold tracking-[0.2em]">SYNOESIS</span>
              <span className="block font-mono text-[10px] text-faint">MADAURE · v0.3</span>
            </span>
          )}
        </div>
        {NAV.map(({ href, label, icon: Icon, key }) => {
          const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              title={`${label} (Alt+${key})`}
              className={cn(
                "flex items-center gap-2.5 rounded-lg border px-2 py-1.5 text-sm transition-colors",
                active ? "glow border-cyan/50 bg-cyan/10 text-cyan" : "border-transparent text-muted hover:text-fg",
              )}
            >
              <Icon className="size-4 shrink-0" />
              {!collapsed && (
                <>
                  <span className="truncate">{label}</span>
                  <span className="ml-auto font-mono text-[10px] text-faint">⌥{key}</span>
                </>
              )}
            </Link>
          );
        })}
        <div className="mt-auto space-y-1">
          <AlertBell collapsed={collapsed} />
          <button
            onClick={() => setPaletteOpen(true)}
            className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-muted hover:text-fg"
          >
            <Search className="size-4" />
            {!collapsed && (
              <>
                Rechercher <span className="ml-auto"><Kbd>Ctrl K</Kbd></span>
              </>
            )}
          </button>
          <button
            onClick={toggleQuestion}
            className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-muted hover:text-fg"
          >
            <Sparkles className="size-4 text-cyan" />
            {!collapsed && (
              <>
                Question <span className="ml-auto"><Kbd>Ctrl J</Kbd></span>
              </>
            )}
          </button>
          <button
            onClick={toggleSidebar}
            className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-faint hover:text-fg"
            aria-label={collapsed ? "Déplier la barre latérale" : "Replier la barre latérale"}
          >
            {collapsed ? <ChevronsRight className="size-4" /> : <ChevronsLeft className="size-4" />}
            {!collapsed && (
              <>
                Replier <span className="ml-auto"><Kbd>[</Kbd></span>
              </>
            )}
          </button>
        </div>
      </nav>
      <main className="relative min-w-0 flex-1 overflow-hidden">{children}</main>
      <Suspense>
        <QuestionPanel />
        <CommandPalette />
      </Suspense>
    </div>
  );
}
