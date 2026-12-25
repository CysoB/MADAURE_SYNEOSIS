"use client";

import { useVirtualizer } from "@tanstack/react-virtual";
import { useRef } from "react";

import { Translated } from "@/components/translation/Translated";
import { CategoryBadge, ConfirmationBadge } from "@/components/ui/badges";
import { Empty } from "@/components/ui/primitives";
import type { EventOut } from "@/lib/api";
import { isMajor } from "@/lib/corpus";
import { formatUtc, isFresh } from "@/lib/format";
import { cn } from "@/lib/utils";

export function EventList({ events, selected, onSelect }: {
  events: EventOut[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const parent = useRef<HTMLDivElement>(null);
  // eslint-disable-next-line react-hooks/incompatible-library -- TanStack Virtual is not memoizable
  const rows = useVirtualizer({
    count: events.length,
    getScrollElement: () => parent.current,
    estimateSize: () => 74,
    overscan: 8,
  });
  if (!events.length) return <Empty>Aucun événement pour ces filtres.</Empty>;
  return (
    <div ref={parent} className="h-full overflow-y-auto" role="list">
      <div style={{ height: rows.getTotalSize(), position: "relative" }}>
        {rows.getVirtualItems().map((row) => {
          const ev = events[row.index];
          return (
            <button
              key={ev.id}
              role="listitem"
              onClick={() => onSelect(ev.id)}
              style={{ position: "absolute", top: 0, left: 0, width: "100%", transform: `translateY(${row.start}px)` }}
              className={cn(
                "flex h-[72px] flex-col gap-1 border-b border-line px-3 py-2 text-left hover:bg-raised",
                selected === ev.id && "bg-cyan/10 shadow-[inset_2px_0_0_var(--color-cyan)]",
              )}
            >
              <span className="flex items-center gap-2">
                {isFresh(ev.created_at) && <span className="live-dot" aria-label="moins d'une heure" />}
                <span className="line-clamp-1 text-sm"><Translated text={ev.title} /></span>
              </span>
              <span className="flex items-center gap-2">
                <CategoryBadge value={ev.category} />
                {isMajor(ev.confirmation_level, ev.independent_origins) && (
                  <span className="font-mono text-[10px] text-cyan">majeur</span>
                )}
                <ConfirmationBadge level={ev.confirmation_level} origins={ev.independent_origins} />
                <span className="ml-auto truncate font-mono text-[10px] text-faint">
                  {ev.place_name ?? ev.country_code ?? "—"} · {formatUtc(ev.event_time ?? ev.first_reported_at)}
                </span>
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
