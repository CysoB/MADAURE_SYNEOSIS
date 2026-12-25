"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useState } from "react";

import { FanChart, type Zone as FanZone } from "@/components/prospective/FanChart";
import { MonthlyForecastPanel } from "@/components/prospective/MonthlyForecast";
import { ViewsComparison } from "@/components/prospective/ViewsComparison";
import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { ConfidenceBadge, type Rating } from "@/components/ui/rating";
import { API_BASE, api, unwrap } from "@/lib/api";

const OpsMap = dynamic(() => import("@/components/map/OpsMap").then((m) => m.OpsMap), { ssr: false });

type Question = { id: string; title: string; country_code: string; horizon_days: number };
type Forecast = {
  id: string;
  question_id: string;
  model: string;
  probability: number | null;
  interval_low: number | null;
  interval_high: number | null;
  forecastable: boolean;
  issued_at: string;
  details?: { note?: string };
  resolves_at: string;
  pmf?: number[];
  threshold?: number | null;
  shares?: Partial<Record<FanZone, number>> | null;
};
type Scenario = {
  id: string;
  kind: string;
  title: string;
  narrative: string;
  probability_low: number | null;
  probability_high: number | null;
  indicators: { name: string; threshold: string; source: string }[];
  verdict: string | null;
  scope: { country?: string };
  evidence_ids?: string[];
  term?: string | null;
  confidence?: Rating["confidence"] | null;
  confidence_reason?: string | null;
};
type Watchlist = { id: string; name: string };
type Followed = {
  watchlist_id: string;
  scenario_id: string;
  indicator_index: number;
  title: string | null;
  indicator: { name?: string; threshold?: string } | null;
  changed: boolean;
};
type Zone = {
  scenario_id: string;
  title: string;
  kind?: string;
  country: string;
  lat: number;
  lon: number;
  role: string;
  exposure: string;
  probability_low: number | null;
  probability_high: number | null;
};
type MapOut = {
  note: string;
  zones: Zone[];
  arcs: { source: number[]; target: number[]; weight: number }[];
};

const TONE: Record<string, { label: string; fill: [number, number, number, number]; shift: [number, number]; ramp: [number, number, number, number][] }> = {
  escalation: {
    label: "Escalade",
    fill: [220, 60, 50, 150],
    shift: [-1.6, 0],
    ramp: [
      [90, 20, 20, 0],
      [140, 30, 28, 80],
      [180, 40, 32, 130],
      [210, 48, 36, 170],
      [235, 60, 42, 210],
      [255, 80, 55, 235],
    ],
  },
  deescalation: {
    label: "Désescalade",
    fill: [16, 170, 90, 150],
    shift: [1.6, 0],
    ramp: [
      [160, 130, 30, 0],
      [190, 160, 40, 90],
      [170, 170, 45, 130],
      [80, 170, 70, 170],
      [30, 165, 85, 210],
      [16, 185, 100, 235],
    ],
  },
  trend: {
    label: "Poursuite",
    fill: [210, 150, 40, 140],
    shift: [0, 1.4],
    ramp: [
      [90, 60, 15, 0],
      [140, 90, 20, 80],
      [180, 120, 30, 130],
      [210, 145, 35, 170],
      [230, 165, 40, 200],
      [245, 185, 50, 220],
    ],
  },
};

function midpoint(zone: { probability_low: number | null; probability_high: number | null }) {
  if (zone.probability_low == null || zone.probability_high == null) return null;
  return (zone.probability_low + zone.probability_high) / 2;
}

function band(low: number | null, high: number | null) {
  if (low == null || high == null) return "probabilité non calculée";
  if (Math.abs(low - high) < 0.005) return `${(low * 100).toFixed(0)} %`;
  return `${(low * 100).toFixed(0)}–${(high * 100).toFixed(0)} %`;
}

export default function Page() {
  const client = useQueryClient();
  const [picked, setPicked] = useState<string | null>(null);
  const [showQuestions, setShowQuestions] = useState(false);
  const [showRest, setShowRest] = useState(false);
  const [showZones, setShowZones] = useState(false);
  const questions = useQuery({
    queryKey: ["forecast-questions"],
    queryFn: () => unwrap(api.GET("/forecasts/questions" as never)) as Promise<Question[]>,
  });
  const forecasts = useQuery({
    queryKey: ["forecasts"],
    queryFn: () => unwrap(api.GET("/forecasts" as never)) as Promise<Forecast[]>,
  });
  const scenarios = useQuery({
    queryKey: ["scenarios"],
    queryFn: () => unwrap(api.GET("/scenarios" as never)) as Promise<Scenario[]>,
  });
  const watchlists = useQuery({
    queryKey: ["watchlists"],
    queryFn: () => unwrap(api.GET("/watchlists" as never)) as Promise<Watchlist[]>,
  });
  const followed = useQuery({
    queryKey: ["followed"],
    queryFn: async () => {
      const response = await fetch(`${API_BASE}/scenarios/followed`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<Followed[]>;
    },
  });
  const map = useQuery({
    queryKey: ["scenario-map"],
    queryFn: async () => {
      const response = await fetch(`${API_BASE}/scenarios/map`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<MapOut>;
    },
  });
  const watch = useMutation({
    mutationFn: async (payload: { scenarioId: string; watchlistId: string; index: number }) => {
      const response = await fetch(`${API_BASE}/scenarios/${payload.scenarioId}/watch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ watchlist_id: payload.watchlistId, indicator_index: payload.index }),
      });
      if (!response.ok) throw new Error(String(response.status));
      return response.json();
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["followed"] });
      void client.invalidateQueries({ queryKey: ["watchlists"] });
    },
  });
  const unfollow = useMutation({
    mutationFn: async (payload: { scenarioId: string; watchlistId: string; index: number }) => {
      const query = new URLSearchParams({ watchlist_id: payload.watchlistId, indicator_index: String(payload.index) });
      const response = await fetch(`${API_BASE}/scenarios/${payload.scenarioId}/watch?${query}`, { method: "DELETE" });
      if (!response.ok) throw new Error(String(response.status));
      return response.json();
    },
    onSuccess: () => void client.invalidateQueries({ queryKey: ["followed"] }),
  });
  const check = useMutation({
    mutationFn: async () => {
      const response = await fetch(`${API_BASE}/scenarios/followed/check`, { method: "POST" });
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<{ alerts: number }>;
    },
  });
  const list = watchlists.data?.[0];
  const questionRows = [...(questions.data ?? [])].sort((left, right) => {
    const leftForecast = (forecasts.data ?? []).find((item) => item.question_id === left.id);
    const rightForecast = (forecasts.data ?? []).find((item) => item.question_id === right.id);
    const leftValue = leftForecast?.forecastable ? (leftForecast.probability ?? -1) : -1;
    const rightValue = rightForecast?.forecastable ? (rightForecast.probability ?? -1) : -1;
    return rightValue - leftValue;
  });
  const visibleQuestions = showQuestions ? questionRows : questionRows.slice(0, 4);
  const scenarioRows = [...(scenarios.data ?? [])].sort((left, right) => (midpoint(right) ?? -1) - (midpoint(left) ?? -1));
  const leadIds = new Set<string>();
  for (const item of scenarioRows.filter((item) => item.kind === "escalation").slice(0, 4)) leadIds.add(item.id);
  for (const item of scenarioRows.slice(0, 4)) leadIds.add(item.id);
  const lead = scenarioRows
    .filter((item) => leadIds.has(item.id))
    .sort((left, right) => {
      const alert = Number(right.kind === "escalation") - Number(left.kind === "escalation");
      if (alert !== 0) return alert;
      return (midpoint(right) ?? -1) - (midpoint(left) ?? -1);
    });
  const rest = scenarioRows.filter((item) => !leadIds.has(item.id));
  const direct = (map.data?.zones ?? []).filter((zone) => zone.role === "direct" && midpoint(zone) != null);
  const zoneRows = [...direct].sort((left, right) => (midpoint(right) ?? -1) - (midpoint(left) ?? -1));
  const visibleZones = showZones ? zoneRows : zoneRows.slice(0, 6);
  const features = direct.map((zone) => {
    const tone = TONE[zone.kind ?? ""] ?? TONE.trend;
    const probability = midpoint(zone) ?? 0;
    return {
      geometry: { coordinates: [zone.lon + tone.shift[0], zone.lat + tone.shift[1]] },
      properties: {
        id: `${zone.scenario_id}-${zone.country}`,
        title: `${zone.country} · ${tone.label} · ${zone.title}`,
        category: "other",
        confirmation_level: "single_source",
        radius: 22 + probability * 40,
        fill: tone.fill,
      },
    };
  });
  const bands = (["escalation", "deescalation", "trend"] as const).map((kind) => ({
    id: kind,
    colorRange: (TONE[kind] ?? TONE.trend).ramp,
    points: direct
      .filter((zone) => (zone.kind ?? "trend") === kind)
      .map((zone) => {
        const tone = TONE[kind] ?? TONE.trend;
        return { lat: zone.lat + tone.shift[1], lon: zone.lon + tone.shift[0], weight: midpoint(zone) ?? 0 };
      }),
  }));
  const focus = direct.find((zone) => `${zone.scenario_id}-${zone.country}` === picked) ?? null;
  const focusScenario = (scenarios.data ?? []).find((item) => item.id === focus?.scenario_id);

  return (
    <div className="h-full space-y-3 overflow-y-auto p-3">
      <Panel title="Questions suivies" className="min-h-min">
        <ul className="grid gap-2 p-3 text-xs lg:grid-cols-2">
          {visibleQuestions.map((q) => {
            const live = (forecasts.data ?? []).find((f) => f.question_id === q.id);
            return (
              <li key={q.id} className="rounded-lg border border-line p-2">
                <p>{q.title}</p>
                <p className="mt-1 font-mono text-faint">
                  {q.country_code} · {q.horizon_days} j
                  {live?.forecastable ? ` · ${band(live.probability, live.probability)}` : " · non prévisible"}
                  {live?.model ? ` · ${live.model}` : ""}
                </p>
                {live?.shares && live.pmf && live.threshold != null ? (
                  <FanChart pmf={live.pmf} threshold={live.threshold} shares={live.shares} issuedAt={live.issued_at} resolvesAt={live.resolves_at} low={live.interval_low} high={live.interval_high} />
                ) : (
                  <p className="mt-1 text-muted">{live?.details?.note ?? "Aucune distribution émise : pas d'éventail."}</p>
                )}
              </li>
            );
          })}
        </ul>
        {questionRows.length > 4 && (
          <div className="px-3 pb-3">
            <Button onClick={() => setShowQuestions((open) => !open)}>
              {showQuestions ? "Replier les questions" : `Voir les ${questionRows.length - 4} autres questions`}
            </Button>
          </div>
        )}
      </Panel>
      <MonthlyForecastPanel />
      <ViewsComparison />
      <Panel title="Indicateurs suivis" className="min-h-min">
        <div className="space-y-2 p-3 text-xs">
          <Button onClick={() => check.mutate()} disabled={check.isPending}>Actualiser et signaler un changement</Button>
          {check.data && <p className="text-faint">{check.data.alerts} alerte(s) créée(s) pour un changement de probabilité.</p>}
          {(followed.data ?? []).length === 0 && <Empty>Aucun indicateur suivi.</Empty>}
          {(followed.data ?? []).map((row, index) => (
            <div key={`${row.watchlist_id}-${row.scenario_id}-${row.indicator_index}-${index}`} className="rounded border border-line p-2">
              <p>{row.title}</p>
              <p className="text-muted">{row.indicator?.name} · {row.indicator?.threshold}</p>
              {row.changed && <Badge tone="amber">probabilité modifiée</Badge>}
              <Button className="mt-1" onClick={() => unfollow.mutate({ scenarioId: row.scenario_id, watchlistId: row.watchlist_id, index: row.indicator_index })}>
                Retirer du suivi
              </Button>
            </div>
          ))}
        </div>
      </Panel>
      <Panel title="Carte des zones nommées par les scénarios" className="shrink-0">
        <p className="px-3 pt-2 text-[11px] text-faint">{map.data?.note} L&apos;intensité est le milieu de l&apos;intervalle de probabilité déjà calculé. Rouge : escalade. Du jaune au vert : désescalade. Ambre : poursuite, qui n&apos;est ni l&apos;une ni l&apos;autre.</p>
        <div className="relative h-[420px] overflow-hidden">
          <div className="pointer-events-none absolute top-3 left-3 z-10 flex max-w-[calc(100%-1.5rem)] flex-wrap gap-2 text-[11px]">
            <span className="rounded border border-red/40 bg-surface/90 px-2 py-1 text-red">Escalade</span>
            <span className="rounded border border-amber/40 bg-surface/90 px-2 py-1 text-amber">Poursuite</span>
            <span className="rounded border border-green/40 bg-surface/90 px-2 py-1 text-green">Désescalade</span>
          </div>
          <OpsMap
            features={features}
            bands={bands}
            arcs={map.data?.arcs ?? []}
            toggles={{ heatmap: true, points: true, arcs: true, zones: false }}
            interactive
            onPick={setPicked}
          />
        </div>
        <div className="space-y-1 px-3 py-2 text-xs">
          {!focus && <p className="text-muted">Cliquez une zone pour lire le pays, le type de scénario et son contexte.</p>}
          {focus && (
            <div className="rounded border border-line p-2">
              <p>{focus.country} · {(TONE[focus.kind ?? ""] ?? TONE.trend).label} · {focus.title}</p>
              <p className="text-faint">{band(focus.probability_low, focus.probability_high)} · part de la distribution déjà émise, pas une prévision certaine</p>
              {focusScenario && <p className="mt-1 max-w-3xl text-muted">{focusScenario.narrative}</p>}
            </div>
          )}
          <ul className="grid gap-1 md:grid-cols-2">
            {visibleZones.map((zone) => (
              <li key={`${zone.scenario_id}-${zone.country}`}>
                <button type="button" onClick={() => setPicked(`${zone.scenario_id}-${zone.country}`)} className="w-full rounded border border-line px-2 py-1 text-left">
                  <span className="text-faint">{zone.country}</span> · {(TONE[zone.kind ?? ""] ?? TONE.trend).label} · {band(zone.probability_low, zone.probability_high)} · <span className="line-clamp-2">{zone.title}</span>
                </button>
              </li>
            ))}
          </ul>
          {zoneRows.length > 6 && (
            <Button onClick={() => setShowZones((open) => !open)}>
              {showZones ? "Replier les zones" : `Voir les ${zoneRows.length - 6} autres zones`}
            </Button>
          )}
        </div>
      </Panel>
      <Panel title="Perspectives" className="min-h-min">
        <p className="px-3 pt-3 text-xs text-muted">Les plus alertantes sont les escalades les plus probables. Les plus probables, quel que soit le sens, viennent avec elles. Le reste se déroule.</p>
        <div className="grid gap-2 p-3 md:grid-cols-3">
          {lead.map((s) => (
            <article key={s.id} className="rounded-lg border border-line p-3 text-xs">
              <div className="mb-1 flex gap-1">
                <Badge tone={s.kind === "escalation" ? "red" : s.kind === "deescalation" ? "green" : "amber"}>{(TONE[s.kind] ?? TONE.trend).label}</Badge>
                <Badge tone="amber">{s.verdict ?? "hypothèse"}</Badge>
                <Badge>{s.scope.country ?? "pays non établi"}</Badge>
              </div>
              <h3 className="text-sm">{s.title}</h3>
              <p className="mt-1 text-muted">{s.narrative}</p>
              <p className="mt-1 font-mono">{band(s.probability_low, s.probability_high)} · part de la distribution émise</p>
              <p className="mt-1 flex flex-wrap items-center gap-1.5">{s.term && <span>{s.term}</span>}<ConfidenceBadge level={s.confidence} reason={s.confidence_reason} /></p>
              <ul className="mt-2 space-y-2">
                {s.indicators.map((ind, index) => {
                  const on = (followed.data ?? []).some((row) => row.scenario_id === s.id && row.indicator_index === index);
                  return (
                    <li key={`${ind.name}-${index}`}>
                      <p className="text-cyan">{ind.name} · {ind.threshold}</p>
                      <Button
                        className="mt-1"
                        disabled={!list || watch.isPending}
                        onClick={() => list && watch.mutate({ scenarioId: s.id, watchlistId: list.id, index })}
                      >
                        {on ? "Indicateur suivi" : "Suivre cet indicateur"}
                      </Button>
                    </li>
                  );
                })}
              </ul>
              {(s.evidence_ids ?? []).length > 0 && <p className="mt-2 text-faint">{s.evidence_ids?.length} preuve(s) citée(s)</p>}
            </article>
          ))}
        </div>
        {rest.length > 0 && (
          <div className="px-3 pb-3">
            <Button onClick={() => setShowRest((open) => !open)}>
              {showRest ? "Replier les autres perspectives" : `Dérouler les ${rest.length} autres perspectives`}
            </Button>
            {showRest && (
              <div className="mt-2 grid gap-2 md:grid-cols-3">
                {rest.map((s) => (
                  <article key={s.id} className="rounded-lg border border-line p-3 text-xs">
                    <div className="mb-1 flex flex-wrap gap-1">
                      <Badge tone={s.kind === "escalation" ? "red" : s.kind === "deescalation" ? "green" : "amber"}>{(TONE[s.kind] ?? TONE.trend).label}</Badge>
                      <Badge>{s.scope.country ?? "pays non établi"}</Badge>
                    </div>
                    <h3 className="text-sm">{s.title}</h3>
                    <p className="mt-1 font-mono">{band(s.probability_low, s.probability_high)}{s.term ? ` · ${s.term}` : ""}</p>
                    <ConfidenceBadge level={s.confidence} reason={s.confidence_reason} />
                    <p className="mt-1 text-muted">{s.narrative}</p>
                  </article>
                ))}
              </div>
            )}
          </div>
        )}
      </Panel>
    </div>
  );
}
