"use client";

import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import dynamic from "next/dynamic";
import { Suspense, useDeferredValue, useState } from "react";

import { EventSheet } from "@/components/events/EventSheet";
import { MergePanel } from "@/components/graph/MergePanel";
import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { API_BASE, api, unwrap } from "@/lib/api";
import { CORPUS_START } from "@/lib/corpus";
import { useAnalystContext } from "@/lib/context";
import { formatUtc } from "@/lib/format";
import { ENTITY_TYPES, RELATION_TYPES } from "@/lib/taxonomy";
import { cn } from "@/lib/utils";

const GraphView = dynamic(() => import("@/components/graph/GraphView").then((m) => m.GraphView), { ssr: false });

const DAY = 86400_000;
const OPENED_AT = Date.now(); // one reference for the page: a render stays pure
const SPAN = Math.max(1, Math.round((OPENED_AT - CORPUS_START.getTime()) / DAY));
const STANCE_FR: Record<string, string> = {
  ally: "allié",
  partner: "partenaire",
  neutral: "neutre",
  rival: "concurrent",
  hostile: "hostile",
  conflict: "conflit",
};

function GraphExplorer() {
  const [ctx, setCtx] = useAnalystContext();
  const [search, setSearch] = useState("");
  const [entityType, setEntityType] = useState("");
  const [hideNoise, setHideNoise] = useState(false);
  const [stateDate, setStateDate] = useState("");
  const [compareDate, setCompareDate] = useState("");
  const [depth, setDepth] = useState<1 | 2>(1);
  const [types, setTypes] = useState<string[]>([]);
  const [asOfDays, setAsOfDaysState] = useState(0); // days before now; 0 = current knowledge
  const [compareDays, setCompareDays] = useState<number | null>(null);
  const [asOf, setAsOf] = useState<string | undefined>(undefined);
  const q = useDeferredValue(search.trim());
  const setAsOfDays = (days: number) => {
    const next = Math.max(0, Math.min(SPAN, days));
    setAsOfDaysState(next);
    setAsOf(next ? new Date(Date.now() - next * DAY).toISOString() : undefined);
  };
  const stateAsOf = stateDate ? new Date(`${stateDate}T00:00:00Z`).toISOString() : asOf;
  const compareAsOf = compareDate
    ? new Date(`${compareDate}T00:00:00Z`).toISOString()
    : compareDays
      ? new Date(OPENED_AT - compareDays * DAY).toISOString()
      : undefined;

  const candidates = useQuery({
    queryKey: ["graph-search", q, entityType],
    queryFn: () =>
      unwrap(
        api.GET("/entities", {
          params: { query: { q: q || undefined, type: entityType ? [entityType] : undefined, limit: 30 } },
        }),
      ),
  });
  const entity = useQuery({
    queryKey: ["entity", ctx.entity],
    enabled: !!ctx.entity,
    queryFn: () => unwrap(api.GET("/entities/{entity_id}", { params: { path: { entity_id: ctx.entity! } } })),
  });
  const graph = useQuery({
    queryKey: ["neighbors", ctx.entity, depth, types, stateAsOf],
    enabled: !!ctx.entity,
    queryFn: () =>
      unwrap(
        api.GET("/graph/neighbors", {
          params: { query: { entity_id: ctx.entity!, depth, types: types.length ? types : undefined, as_of: stateAsOf } },
        }),
      ),
  });
  const timeline = useQuery({
    queryKey: ["timeline", ctx.entity, asOf],
    enabled: !!ctx.entity,
    queryFn: () =>
      unwrap(api.GET("/entities/{entity_id}/timeline", { params: { path: { entity_id: ctx.entity! }, query: { as_of: asOf } } })),
  });
  const stances = useQuery({
    queryKey: ["stances", ctx.entity],
    enabled: !!ctx.entity,
    queryFn: async () => {
      const response = await fetch(`${API_BASE}/entities/${ctx.entity}/stances`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<{ other_id: string; other_name: string; stance: string; confidence: number; quote: string; claim_id: string }[]>;
    },
  });
  const factions = useQuery({
    queryKey: ["factions"],
    queryFn: async () => {
      const response = await fetch(`${API_BASE}/factions`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<{ groups: { stance: string; kind: string; method?: string; cohesion: number; confidence: number; central: string[]; members: { id: string; name: string }[] }[] }>;
    },
  });
  const history = useQuery({
    queryKey: ["entity-history", ctx.entity, stateAsOf, compareAsOf],
    enabled: !!ctx.entity,
    queryFn: async () => {
      const query = new URLSearchParams();
      if (stateAsOf) query.set("at", stateAsOf);
      if (compareAsOf) query.set("compare", compareAsOf);
      const response = await fetch(`${API_BASE}/entities/${ctx.entity}/history?${query}`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<{
        relations: { edge_key: string; other_name: string; type: string; label: string | null; sources: { source_id: string; quote: string }[] }[];
        appeared: { edge_key: string; other_name: string; type: string; label: string | null }[];
        disappeared: { edge_key: string; other_name: string; type: string; label: string | null }[];
        stance_changes: { from: string; to: string; at: string }[];
        events: { id: string; title: string; time: string | null }[];
      }>;
    },
  });
  const compared = useQuery({
    queryKey: ["neighbors-compare", ctx.entity, depth, types, compareAsOf],
    enabled: !!ctx.entity && (!!compareDate || compareDays !== null),
    queryFn: () =>
      unwrap(
        api.GET("/graph/neighbors", {
          params: { query: { entity_id: ctx.entity!, depth, types: types.length ? types : undefined, as_of: compareAsOf } },
        }),
      ),
  });
  const edgeKey = (edge: { source: string; target: string; type: string }) => {
    const [a, b] = [edge.source, edge.target].sort();
    return `${a}|${b}|${edge.type}`;
  };
  const currentKeys = new Set((graph.data?.edges ?? []).map(edgeKey));
  const pastKeys = new Set((compared.data?.edges ?? []).map(edgeKey));
  const comparing = !!compareDate || compareDays !== null;
  const appeared = (graph.data?.edges ?? []).filter((edge) => comparing && !pastKeys.has(edgeKey(edge)));
  const gone = (compared.data?.edges ?? []).filter((edge) => comparing && !currentKeys.has(edgeKey(edge)));

  return (
    <div className="grid h-full min-h-0 grid-rows-[minmax(0,9.5rem)_minmax(0,1fr)] gap-3 overflow-hidden p-3 lg:grid-cols-[300px_minmax(0,1fr)] lg:grid-rows-1">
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
            <select
              value={entityType}
              onChange={(event) => setEntityType(event.target.value)}
              className="mx-2 mb-1 rounded-md border border-line bg-raised px-2 py-1 text-[11px]"
              aria-label="Type d'entité"
            >
              <option value="">Tous les types</option>
              <option value="place">Pays et lieux</option>
              <option value="person">Personnalités</option>
              <option value="organization">Gouvernements, institutions, organisations</option>
              <option value="armed_group">Armées et groupes armés</option>
              <option value="facility">Infrastructures</option>
            </select>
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
        {factions.isSuccess && (factions.data?.groups.length ?? 0) === 0 && (
          <Panel title="Regroupements · hypothèse" className="max-h-36 min-h-0">
            <p className="p-2 text-[11px] text-faint">
              Aucun groupe pour l’instant. Une paire de postures doit revenir dans deux documents, et une communauté de graphe doit être assez dense. Une similarité ne crée pas de faction.
            </p>
          </Panel>
        )}
        {(factions.data?.groups.length ?? 0) > 0 && (
          <Panel title="Regroupements · hypothèse" className="max-h-36 min-h-0 overflow-y-auto">
            <p className="px-2 pt-2 text-[10px] text-faint">Co-occurrence dans des assertions qui contiennent un indice de posture. Ce n’est pas une alliance attestée.</p>
            <ul className="space-y-1 p-2 text-[11px]">
              {factions.data!.groups.map((group, index) => (
                <li key={`${group.stance}-${index}`}>
                  <span className="text-amber">{STANCE_FR[group.stance] ?? group.stance}</span>
                  <span className="text-faint"> · {group.kind} · {group.method ?? "recurrent-stance"} · cohésion {group.cohesion.toFixed(2)} · confiance {group.confidence.toFixed(2)} · </span>
                  {group.members.map((member) => member.name).join(", ")}
                </li>
              ))}
            </ul>
          </Panel>
        )}
        {entity.data && <MergePanel key={entity.data.id} entity={entity.data} onOpen={(id) => void setCtx({ entity: id })} />}
        {entity.data && (
          <Panel title="Chronologie de l'entité" className="hidden max-h-[38%] min-h-0 lg:flex">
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
          <div className="flex max-w-full items-center gap-2 overflow-x-auto text-[11px] whitespace-nowrap">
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
          <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2 text-xs">
            <span className="text-muted">État au</span>
            <input
              type="range"
              min={0}
              max={SPAN}
              step={1}
              value={SPAN - asOfDays}
              onChange={(e) => setAsOfDays(SPAN - Number(e.target.value))}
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
            <Button tone={hideNoise ? "primary" : "ghost"} onClick={() => setHideNoise((value) => !value)}>
              {hideNoise ? "co-mentions masquées" : "masquer le bruit"}
            </Button>
            {graph.data && (
              <span className="ml-auto font-mono text-[10px] text-faint">
                {graph.data.nodes.length} nœuds · {graph.data.edges.length} relations
              </span>
            )}
            <input
              type="date"
              min="2026-09-01"
              aria-label="État au"
              value={stateDate}
              className="rounded-md border border-line bg-raised px-1.5 py-0.5 text-[11px]"
              onChange={(event) => setStateDate(event.target.value)}
            />
            <input
              type="date"
              min="2026-09-01"
              aria-label="Comparer au"
              value={compareDate}
              className="rounded-md border border-line bg-raised px-1.5 py-0.5 text-[11px]"
              onChange={(event) => {
                setCompareDate(event.target.value);
                if (!event.target.value) {
                  setCompareDays(null);
                  return;
                }
                const target = new Date(`${event.target.value}T00:00:00Z`).getTime();
                setCompareDays(Math.max(0, Math.min(SPAN, Math.round((Date.now() - target) / DAY))));
              }}
            />
            <Button tone="ghost" onClick={() => setCompareDays((days) => (days === null ? SPAN : null))}>
              {compareDays === null ? "Comparer à septembre 2026" : "Masquer la comparaison"}
            </Button>
          </div>
          {comparing && (
            <div className="grid grid-cols-2 gap-2 border-b border-line px-3 py-1.5 text-[11px] text-muted">
              <p>
                État {stateDate || "actuel"} : {(graph.data?.edges ?? []).length} relation(s). Comparé à {compareDate || "septembre 2026"} : {appeared.length} en plus, {gone.length} en moins.
              </p>
              <p>
                Disparues : {gone.slice(0, 4).map((edge) => edge.type).join(", ") || "aucune"}.
                Apparues : {appeared.slice(0, 4).map((edge) => edge.type).join(", ") || "aucune"}.
              </p>
            </div>
          )}
          {history.data && (
            <div className="max-h-28 overflow-y-auto border-b border-line px-3 py-1.5 text-[11px] text-muted">
              <p>
                Historique : {history.data.relations.length} relation(s) visibles, {history.data.appeared.length} apparue(s), {history.data.disappeared.length} disparue(s), {history.data.stance_changes.length} changement(s) de posture.
              </p>
              {history.data.stance_changes.slice(0, 3).map((change) => (
                <p key={`${change.at}-${change.from}-${change.to}`}>
                  Posture {change.from} → {change.to} · {change.at.slice(0, 10)}
                </p>
              ))}
              {history.data.relations.slice(0, 3).map((row) => (
                <p key={row.edge_key}>
                  {row.other_name} · {row.label ?? row.type}
                  {row.sources[0] ? ` · ${row.sources[0].source_id} · ${row.sources[0].quote}` : ""}
                </p>
              ))}
            </div>
          )}
          {(stances.data ?? []).length > 0 && (
            <ul className="max-h-24 space-y-1 overflow-y-auto border-b border-line px-3 py-1.5 text-[11px]">
              {stances.data!.map((row) => (
                <li key={row.claim_id + row.other_id}>
                  <button className="text-cyan" onClick={() => void setCtx({ entity: row.other_id })}>{row.other_name}</button>
                  <span className="text-muted"> · {STANCE_FR[row.stance] ?? row.stance} · {row.confidence.toFixed(2)}</span>
                  <span className="block truncate text-faint" title={row.quote}>{row.quote}</span>
                </li>
              ))}
            </ul>
          )}
          <div className="flex min-h-0 min-w-0 flex-1">
            <div className="relative min-h-[280px] w-full min-w-0 flex-1">
              {!ctx.entity && <Empty>Choisissez une entité pour explorer ses relations.</Empty>}
              {graph.data && graph.data.nodes.length > 0 && (
                <GraphView
                  data={graph.data}
                  focus={ctx.entity}
                  hideNoise={hideNoise}
                  onFocus={(id, kind) => void (kind === "entity" ? setCtx({ entity: id }) : setCtx({ event: id }))}
                />
              )}
              {graph.data && graph.data.nodes.length === 0 && <Empty>Aucune relation connue à cette date.</Empty>}
            </div>
            {ctx.entity && (
              <aside className="flex w-72 shrink-0 flex-col border-l border-line" aria-label="Événements de l'entité">
                <p className="border-b border-line px-2 py-1.5 text-[11px] tracking-wide text-muted uppercase">
                  Événements · {timeline.data?.length ?? "…"}
                </p>
                <ol className="min-h-0 flex-1 space-y-1 overflow-y-auto p-1.5 text-xs">
                  {timeline.isSuccess && timeline.data.length === 0 && <Empty>Aucun événement pour cette entité.</Empty>}
                  {(timeline.data ?? []).map((item) => (
                    <li key={item.event_id}>
                      <button
                        type="button"
                        onClick={() => void setCtx({ event: item.event_id })}
                        className={cn(
                          "w-full rounded px-1.5 py-1 text-left hover:bg-raised",
                          ctx.event === item.event_id && "bg-cyan/10 text-cyan",
                        )}
                      >
                        <span className="font-mono text-[10px] text-faint">{formatUtc(item.time_from ?? item.recorded_from, false)}</span>
                        <span className="mt-0.5 line-clamp-3 block">{item.title}</span>
                      </button>
                    </li>
                  ))}
                </ol>
              </aside>
            )}
          </div>
        </div>
      </Panel>
      {ctx.event && (
        <div className="fixed inset-y-0 right-0 z-50 w-[min(440px,100vw)] shadow-2xl">
          <EventSheet id={ctx.event} onClose={() => void setCtx({ event: null })} />
        </div>
      )}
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
