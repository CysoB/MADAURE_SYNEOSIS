"use client";

import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import dynamic from "next/dynamic";
import { Suspense, useDeferredValue, useState } from "react";

import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";
import { useAnalystContext } from "@/lib/context";
import { formatUtc } from "@/lib/format";
import { ENTITY_TYPES, RELATION_TYPES } from "@/lib/taxonomy";
import { cn } from "@/lib/utils";

const GraphView = dynamic(() => import("@/components/graph/GraphView").then((m) => m.GraphView), { ssr: false });

const DAY = 86400_000;

function GraphExplorer() {
  const [ctx, setCtx] = useAnalystContext();
  const [search, setSearch] = useState("");
  const [depth, setDepth] = useState<1 | 2>(1);
  const [types, setTypes] = useState<string[]>([]);
  const [asOfDays, setAsOfDaysState] = useState(0); // days before now; 0 = current knowledge
  const [asOf, setAsOf] = useState<string | undefined>(undefined);
  const q = useDeferredValue(search.trim());
  const setAsOfDays = (days: number) => {
    setAsOfDaysState(days);
    setAsOf(days ? new Date(Date.now() - days * DAY).toISOString() : undefined);
  };

  const candidates = useQuery({
    queryKey: ["graph-search", q],
    queryFn: () => unwrap(api.GET("/entities", { params: { query: { q: q || undefined, limit: 30 } } })),
  });
  const entity = useQuery({
    queryKey: ["entity", ctx.entity],
    enabled: !!ctx.entity,
    queryFn: () => unwrap(api.GET("/entities/{entity_id}", { params: { path: { entity_id: ctx.entity! } } })),
  });
  const graph = useQuery({
    queryKey: ["neighbors", ctx.entity, depth, types, asOf],
    enabled: !!ctx.entity,
    queryFn: () =>
      unwrap(
        api.GET("/graph/neighbors", {
          params: { query: { entity_id: ctx.entity!, depth, types: types.length ? types : undefined, as_of: asOf } },
        }),
      ),
  });
  const timeline = useQuery({
    queryKey: ["timeline", ctx.entity, asOf],
    enabled: !!ctx.entity,
    queryFn: () =>
      unwrap(api.GET("/entities/{entity_id}/timeline", { params: { path: { entity_id: ctx.entity! }, query: { as_of: asOf } } })),
  });

  return (
    <div className="grid h-full grid-cols-1 gap-3 p-3 lg:grid-cols-[300px_minmax(0,1fr)]">
      <div className="flex min-h-0 flex-col gap-3">
        <Panel title="Entité" className="min-h-0 flex-1">
          <div className="flex h-full flex-col">
            <label className="m-2 flex items-center gap-1.5 rounded-md border border-line px-2 py-1">
              <Search className="size-3.5 text-faint" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Rechercher une entité"
                className="w-full bg-transparent text-xs focus:outline-none"
              />
            </label>
            <ul className="min-h-0 flex-1 overflow-y-auto px-1 pb-2">
              {(candidates.data?.items ?? []).map((e) => (
                <li key={e.id}>
                  <button
                    onClick={() => void setCtx({ entity: e.id })}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-xs hover:bg-raised",
                      ctx.entity === e.id && "bg-cyan/10 text-cyan",
                    )}
                  >
                    <span className="size-2 shrink-0 rounded-full" style={{ background: ENTITY_TYPES[e.type]?.color ?? "#94A3B8" }} />
                    <span className="truncate">{e.name}</span>
                    <span className="ml-auto font-mono text-[10px] text-faint">{e.mention_count}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </Panel>
        {entity.data && (
          <Panel title="Chronologie de l'entité" className="max-h-[38%] min-h-0">
            <ol className="h-full space-y-1 overflow-y-auto p-2 text-xs">
              {(timeline.data ?? []).length === 0 && <Empty>Aucun événement.</Empty>}
              {(timeline.data ?? []).map((t) => (
                <li key={t.event_id}>
                  <a href={`/events?event=${t.event_id}`} className="block rounded px-1.5 py-1 hover:bg-raised">
                    <span className="font-mono text-[10px] text-faint">{formatUtc(t.time_from ?? t.recorded_from, false)}</span>{" "}
                    <span className="line-clamp-2">{t.title}</span>
                  </a>
                </li>
              ))}
            </ol>
          </Panel>
        )}
      </div>

      <Panel
        title={entity.data ? `Graphe · ${entity.data.name}` : "Graphe"}
        className="h-full"
        actions={
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <div className="flex rounded-md border border-line p-0.5">
              {[1, 2].map((d) => (
                <button key={d} onClick={() => setDepth(d as 1 | 2)} className={cn("rounded px-1.5", depth === d && "bg-cyan/15 text-cyan")}>
                  profondeur {d}
                </button>
              ))}
            </div>
            {Object.entries(RELATION_TYPES).map(([key, label]) => (
              <button
                key={key}
                aria-pressed={types.includes(key)}
                onClick={() => setTypes((t) => (t.includes(key) ? t.filter((x) => x !== key) : [...t, key]))}
                className={cn("rounded-md border px-1.5", types.includes(key) ? "border-line-strong text-fg" : "border-line text-muted")}
              >
                {label}
              </button>
            ))}
          </div>
        }
      >
        <div className="flex h-full flex-col">
          <div className="flex items-center gap-3 border-b border-line px-3 py-2 text-xs">
            <span className="text-muted">État au</span>
            <input
              type="range"
              min={0}
              max={30}
              step={1}
              value={30 - asOfDays}
              onChange={(e) => setAsOfDays(30 - Number(e.target.value))}
              className="w-56 accent-cyan"
              aria-label="Date de connaissance"
            />
            <span className="font-mono text-[11px] text-cyan">{asOf ? formatUtc(asOf) : "maintenant"}</span>
            {asOfDays > 0 && (
              <Button tone="ghost" onClick={() => setAsOfDays(0)}>
                réinitialiser
              </Button>
            )}
            {graph.data?.truncated && <Badge tone="amber">limité à {graph.data.nodes.length} nœuds</Badge>}
            {graph.data && (
              <span className="ml-auto font-mono text-[10px] text-faint">
                {graph.data.nodes.length} nœuds · {graph.data.edges.length} relations
              </span>
            )}
          </div>
          <div className="relative min-h-[360px] flex-1">
            {!ctx.entity && <Empty>Choisissez une entité pour explorer ses relations.</Empty>}
            {graph.data && graph.data.nodes.length > 0 && (
              <GraphView
                data={graph.data}
                focus={ctx.entity}
                onFocus={(id, kind) => void (kind === "entity" ? setCtx({ entity: id }) : setCtx({ event: id }))}
              />
            )}
            {graph.data && graph.data.nodes.length === 0 && <Empty>Aucune relation connue à cette date.</Empty>}
          </div>
        </div>
      </Panel>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <GraphExplorer />
    </Suspense>
  );
}
