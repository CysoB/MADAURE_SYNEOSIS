"use client";

import { useQuery } from "@tanstack/react-query";

import { FLOW } from "@/components/qa/AnswerFacts";
import { Badge, Empty, Panel } from "@/components/ui/primitives";
import { Skeleton } from "@/components/ui/Skeleton";
import { api, unwrap } from "@/lib/api";
import { formatNumber } from "@/lib/format";

type Step = { documents: number; median_min: number; p95_min: number } | null;
type Freshness = {
  families: { family: string; target_min: number | null; late: boolean | null; steps: Record<string, Step> }[];
  changes: { modified: number; retracted: number; claims_withdrawn: number; awaiting_recheck: number };
};
type Route = {
  flow: string; questions: number; without_model: number; cached: number; tokens_per_question: number;
  latency_p50_ms: number | null; abstained: number; degraded: number; faithfulness: number | null;
};
type Routes = { routes: Route[]; cache: Record<string, number> };

const TH = "px-3 py-2 text-left font-medium text-muted";
const TD = "px-3 py-1.5";
const MONO = `${TD} font-mono`;
const STEPS: [string, string][] = [
  ["collection", "Publication → collecte"],
  ["index", "Collecte → index"],
  ["analysis", "Collecte → analyse"],
  ["translation", "Collecte → traduction"],
];
const COLUMNS = ["Façon de répondre", "Questions", "Sans modèle", "Du cache", "Jetons par question", "Durée médiane", "Abstentions", "Fidélité"];

function wait(minutes: number): string {
  if (minutes < 1) return "< 1 min";
  if (minutes < 120) return `${formatNumber(Math.round(minutes))} min`;
  return minutes < 2880 ? `${formatNumber(Math.round(minutes / 60))} h` : `${formatNumber(Math.round(minutes / 1440))} j`;
}

export function FreshnessPanel({ hours }: { hours: number }) {
  const { data, isLoading, isError } = useQuery({
    queryKey: ["freshness", hours],
    queryFn: () => unwrap(api.GET("/health/freshness", { params: { query: { hours } } })) as Promise<unknown> as Promise<Freshness>,
    refetchInterval: 600_000,
    staleTime: 300_000,
  });
  return (
    <Panel title="Fraîcheur par famille de sources, médiane et 95e centile">
      {isLoading && <Skeleton lines={5} />}
      {isError && <Empty>Délais indisponibles.</Empty>}
      {data?.families.length === 0 && <Empty>Aucun document collecté sur la période.</Empty>}
      {!!data?.families.length && (
        <div className="overflow-x-auto" data-testid="freshness">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-line">
                <th className={TH}>Famille</th><th className={TH}>Objectif</th>
                {STEPS.map(([key, label]) => <th key={key} className={TH}>{label}</th>)}
              </tr>
            </thead>
            <tbody>
              {data.families.map((f) => (
                <tr key={f.family} className="border-b border-line/60">
                  <td className={TD}>
                    {f.family} {f.late !== null && <Badge tone={f.late ? "amber" : "green"}>{f.late ? "en retard" : "tenu"}</Badge>}
                  </td>
                  <td className={MONO}>{f.target_min === null ? "—" : wait(f.target_min)}</td>
                  {STEPS.map(([key]) => {
                    const step = f.steps[key];
                    if (!step) return <td key={key} className={`${TD} text-muted`}>non mesuré</td>;
                    return <td key={key} className={MONO} title={`${formatNumber(step.documents)} documents`}>{wait(step.median_min)} <span className="text-muted">/ {wait(step.p95_min)}</span></td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && (
        <p className="px-3 py-2 text-[11px] text-muted">
          Sur la période : {formatNumber(data.changes.modified)} articles modifiés par leur source, {formatNumber(data.changes.retracted)} retirés,{" "}
          {formatNumber(data.changes.claims_withdrawn)} assertions retirées. {formatNumber(data.changes.awaiting_recheck)} articles à relire. L’objectif porte sur la collecte.
        </p>
      )}
    </Panel>
  );
}

function cacheSentence(c: Record<string, number>): string {
  const exact = c.hit_exact ?? 0;
  const near = c.hit_semantic ?? 0;
  const asked = exact + near + (c.miss ?? 0);
  if (!asked) return "aucune question de recherche posée depuis sa remise à zéro.";
  return `${formatNumber(exact + near)} réponses servies sur ${formatNumber(asked)} questions de recherche (${formatNumber(exact)} identiques, ${formatNumber(near)} équivalentes), ${formatNumber(c.tokens_saved ?? 0)} jetons épargnés, ${formatNumber(c.invalidated ?? 0)} réponses retirées après un changement de preuve.`;
}

export function RoutesPanel() {
  const { data, isLoading, isError } = useQuery({
    queryKey: ["answer-routes"],
    queryFn: () => unwrap(api.GET("/health/routes", { params: { query: { days: 7 } } })) as Promise<unknown> as Promise<Routes>,
    refetchInterval: 60_000,
  });
  return (
    <Panel title="Coût et qualité par façon de répondre, 7 jours">
      {isLoading && <Skeleton lines={4} />}
      {isError && <Empty>Mesures indisponibles.</Empty>}
      {data?.routes.length === 0 && <Empty>Aucune question posée sur la période.</Empty>}
      {!!data?.routes.length && (
        <div className="overflow-x-auto" data-testid="routes">
          <table className="w-full text-xs">
            <thead><tr className="border-b border-line">{COLUMNS.map((c) => <th key={c} className={TH}>{c}</th>)}</tr></thead>
            <tbody>
              {data.routes.map((r) => (
                <tr key={r.flow} className="border-b border-line/60">
                  <td className={TD}>{FLOW[r.flow] ?? r.flow} {r.degraded > 0 && <Badge tone="amber">{r.degraded} sans synthèse</Badge>}</td>
                  <td className={MONO}>{formatNumber(r.questions)}</td>
                  <td className={MONO}>{formatNumber(r.without_model)}</td>
                  <td className={MONO}>{formatNumber(r.cached)}</td>
                  <td className={MONO}>{formatNumber(r.tokens_per_question)}</td>
                  <td className={MONO}>{r.latency_p50_ms === null ? "non mesurée" : `${formatNumber(r.latency_p50_ms)} ms`}</td>
                  <td className={MONO}>{formatNumber(r.abstained)}</td>
                  <td className={MONO}>{r.faithfulness === null ? "—" : `${Math.round(r.faithfulness * 100)} %`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="px-3 py-2 text-[11px] text-muted" data-testid="cache-metrics">
        Cache : {cacheSentence(data?.cache ?? {})} Fidélité : part des phrases écrites que le vérificateur a gardées.
      </p>
    </Panel>
  );
}
