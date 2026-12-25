"use client";

import { FileText, MapPin } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import Link from "next/link";
import { useRef, useState } from "react";

import { Empty, Panel } from "@/components/ui/primitives";
import { Translated } from "@/components/translation/Translated";
import { ageLabel, formatUtc } from "@/lib/format";
import type { LiveItem, LiveState } from "@/lib/queries";

const STATE: Record<LiveState, string> = {
  connecting: "Connexion…",
  live: "LIVE",
  reconnecting: "Reconnexion…",
};

export function LiveBadge({ state, lastAt }: { state: LiveState; lastAt: string | null }) {
  return (
    <span className="flex items-center gap-1.5 font-mono text-[11px]" role="status" data-testid="live-state">
      <span className={state === "live" ? "live-dot" : "size-2 rounded-full bg-amber"} aria-hidden />
      <span className={state === "live" ? "text-green" : "text-amber"}>{STATE[state]}</span>
      {lastAt && <span className="text-muted">{formatUtc(lastAt).slice(11)}</span>}
    </span>
  );
}

/** While the reader has scrolled down, new items wait behind a counter: the list never jumps. */
export function LiveFeed({ items, state, lastAt }: { items: LiveItem[]; state: LiveState; lastAt: string | null }) {
  const reduced = useReducedMotion();
  const box = useRef<HTMLUListElement>(null);
  const [frozen, setFrozen] = useState<LiveItem[] | null>(null);
  const shown = frozen ?? items;
  const known = new Set(shown.map((i) => i.id));
  const waiting = frozen ? items.filter((i) => !known.has(i.id)).length : 0;
  const release = () => {
    setFrozen(null);
    box.current?.scrollTo({ top: 0, behavior: reduced ? "auto" : "smooth" });
  };
  return (
    <Panel title="Fil live" className="h-full" actions={<LiveBadge state={state} lastAt={lastAt} />}>
      <div className="relative">
        {waiting > 0 && (
          <button
            type="button"
            onClick={release}
            className="absolute top-1.5 left-1/2 z-10 -translate-x-1/2 rounded-full border border-cyan/60 bg-surface-solid px-3 py-0.5 text-[11px] text-cyan shadow-lg"
          >
            {waiting} nouveau{waiting > 1 ? "x" : ""}
          </button>
        )}
        <ul
          ref={box}
          className="h-52 space-y-px overflow-x-hidden overflow-y-auto p-1.5"
          onScroll={(e) => {
            const down = e.currentTarget.scrollTop > 8;
            if (down && !frozen) setFrozen(items);
            else if (!down && frozen) setFrozen(null);
          }}
        >
          {shown.length === 0 && <Empty>En attente de nouveaux éléments…</Empty>}
          <AnimatePresence initial={false}>
            {shown.map((item) => (
              <motion.li
                key={`${item.kind}-${item.id}`}
                layout={reduced ? false : "position"}
                initial={reduced ? false : { opacity: 0, x: 28 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ duration: 0.28, ease: "easeOut" }}
                className="relative"
              >
                {item.fresh && <span className="accent-fade absolute inset-y-1 left-0 w-0.5 rounded bg-cyan" aria-hidden />}
                <Link
                  href={item.kind === "event" ? `/events?event=${item.id}` : "/events"}
                  className="flex gap-2 rounded-md px-2 py-1 hover:bg-raised"
                >
                  {item.kind === "event" ? (
                    <MapPin className="mt-0.5 size-3.5 shrink-0 text-cyan" />
                  ) : (
                    <FileText className="mt-0.5 size-3.5 shrink-0 text-faint" />
                  )}
                  <span className="min-w-0">
                    <span className="line-clamp-2 text-xs" dir="auto"><Translated text={item.title} /></span>
                    <span className="font-mono text-[10px] text-muted">{item.meta} · {ageLabel(item.at)}</span>
                  </span>
                </Link>
              </motion.li>
            ))}
          </AnimatePresence>
        </ul>
      </div>
    </Panel>
  );
}
