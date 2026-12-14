"use client";

import { Search } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useDeferredValue, useState } from "react";

import { ContextFilters } from "@/components/events/Filters";
import { EventList } from "@/components/events/EventList";
import { EventSheet } from "@/components/events/EventSheet";
import { Panel } from "@/components/ui/primitives";
import { useAnalystContext } from "@/lib/context";
import { API_BASE } from "@/lib/api";
import { useEvents, useSources } from "@/lib/queries";
import { CONFIRMATION } from "@/lib/taxonomy";
import { cn } from "@/lib/utils";

function EventsView() {
  const [ctx, setCtx] = useAnalystContext();
  const [text, setText] = useState("");
  const [confirmation, setConfirmation] = useState<string[]>([]);
  const params = useSearchParams();
  const [source, setSource] = useState(params.get("source") ?? "");
  const [tone, setTone] = useState("");
  const [semantic, setSemantic] = useState<{ kind: string; title: string; score: number | null }[]>([]);
  const [relation, setRelation] = useState("");
  const [minConfidence, setMinConfidence] = useState("");
  const sources = useSources();
  const q = useDeferredValue(text);
  const events = useEvents(ctx, { q, confirmation, source, tone });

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
            <div className="flex flex-wrap gap-1.5">
              <select
                value={source}
                onChange={(e) => setSource(e.target.value)}
                className="rounded-md border border-line bg-raised px-1.5 py-0.5 text-[11px]"
                aria-label="Média"
              >
                <option value="">Tous les médias</option>
                {(sources.data ?? []).map((item) => (
                  <option key={item.id} value={item.id}>{item.name}</option>
                ))}
              </select>
              <select
                value={tone}
                onChange={(e) => setTone(e.target.value)}
                className="rounded-md border border-line bg-raised px-1.5 py-0.5 text-[11px]"
                aria-label="Ton"
              >
                <option value="">Tous les tons</option>
                <option value="negative">Ton critique</option>
                <option value="positive">Ton favorable</option>
                <option value="mixed">Ton partagé</option>
                <option value="neutral">Ton neutre</option>
              </select>
              <button
                type="button"
                className="rounded-md border border-line px-2 py-0.5 text-[11px] text-cyan"
                onClick={() => {
                  if (text.trim().length < 2) return;
                  const query = new URLSearchParams({ q: text.trim(), semantic: "true", limit: "12" });
                  if (tone) query.set("tone", tone);
                  if (source) query.set("source_id", source);
                  if (relation) query.set("relation", relation);
                  if (minConfidence) query.set("min_confidence", minConfidence);
                  if (ctx.cat[0]) query.set("category", ctx.cat[0]);
                  if (ctx.country[0]) query.set("country", ctx.country[0]);
                  if (ctx.from) query.set("date_from", ctx.from.toISOString());
                  if (ctx.to) query.set("date_to", ctx.to.toISOString());
                  if (ctx.event) query.set("similar_to", ctx.event);
                  void fetch(`${API_BASE}/search?${query}`)
                    .then((response) => response.json())
                    .then((body: { hits: { kind: string; title: string; score: number | null }[] }) => {
                      setSemantic(body.hits);
                    });
                }}
              >
                Recherche hybride
              </button>
              <select value={relation} onChange={(e) => setRelation(e.target.value)} className="rounded-md border border-line bg-raised px-2 py-0.5 text-[11px]" aria-label="Relation">
                <option value="">Relation</option>
                <option value="stance">posture</option>
                <option value="ally">allié</option>
                <option value="hostile">hostile</option>
                <option value="conflict">conflit</option>
              </select>
              <select value={minConfidence} onChange={(e) => setMinConfidence(e.target.value)} className="rounded-md border border-line bg-raised px-2 py-0.5 text-[11px]" aria-label="Confiance minimale">
                <option value="">Confiance</option>
                <option value="0.5">≥ 0,50</option>
                <option value="0.7">≥ 0,70</option>
              </select>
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
          {semantic.length > 0 && (
            <ul className="max-h-28 space-y-1 overflow-y-auto border-b border-line px-3 py-2 text-[11px] text-muted">
              {semantic.map((hit, index) => (
                <li key={`${hit.kind}-${hit.title}-${index}`}>
                  {hit.kind} · {hit.title}
                  {hit.score != null ? ` · ${hit.score.toFixed(3)}` : ""}
                </li>
              ))}
            </ul>
          )}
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
