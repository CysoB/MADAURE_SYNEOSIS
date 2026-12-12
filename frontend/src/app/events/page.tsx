"use client";

import { Search } from "lucide-react";
import { Suspense, useDeferredValue, useState } from "react";

import { ContextFilters } from "@/components/events/Filters";
import { EventList } from "@/components/events/EventList";
import { EventSheet } from "@/components/events/EventSheet";
import { Panel } from "@/components/ui/primitives";
import { useAnalystContext } from "@/lib/context";
import { useEvents } from "@/lib/queries";
import { CONFIRMATION } from "@/lib/taxonomy";
import { cn } from "@/lib/utils";

function EventsView() {
  const [ctx, setCtx] = useAnalystContext();
  const [text, setText] = useState("");
  const [confirmation, setConfirmation] = useState<string[]>([]);
  const q = useDeferredValue(text);
  const events = useEvents(ctx, { q, confirmation });

  return (
    <div className="grid h-full grid-cols-1 gap-3 p-3 lg:grid-cols-[minmax(0,1fr)_minmax(380px,40%)]">
      <Panel
        title={`Événements · ${events.data?.total ?? "…"}`}
        className="h-full"
        actions={
          <label className="flex items-center gap-1.5 rounded-md border border-line px-2 py-0.5">
            <Search className="size-3.5 text-faint" />
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Filtrer le texte"
              className="w-40 bg-transparent text-xs focus:outline-none"
            />
          </label>
        }
      >
        <div className="flex h-full flex-col">
          <div className="space-y-2 border-b border-line px-3 py-2">
            <ContextFilters />
            <div className="flex gap-1.5">
              {Object.entries(CONFIRMATION).map(([key, c]) => (
                <button
                  key={key}
                  aria-pressed={confirmation.includes(key)}
                  onClick={() =>
                    setConfirmation((list) => (list.includes(key) ? list.filter((x) => x !== key) : [...list, key]))
                  }
                  className={cn(
                    "rounded-md border px-2 py-0.5 text-[11px]",
                    confirmation.includes(key) ? "border-line-strong bg-raised text-fg" : "border-line text-muted",
                  )}
                >
                  {c.label}
                </button>
              ))}
            </div>
          </div>
          <div className="min-h-0 flex-1">
            <EventList events={events.data?.items ?? []} selected={ctx.event} onSelect={(id) => setCtx({ event: id })} />
          </div>
        </div>
      </Panel>
      {ctx.event ? (
        <EventSheet id={ctx.event} onClose={() => setCtx({ event: null })} />
      ) : (
        <div className="panel hidden place-items-center text-sm text-muted lg:grid">
          Sélectionnez un événement pour ouvrir sa fiche.
        </div>
      )}
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <EventsView />
    </Suspense>
  );
}
