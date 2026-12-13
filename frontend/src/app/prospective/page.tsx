"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";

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
};
type Score = { question_id: string; model: string; brier: number | null; reference: boolean };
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
};
type Watchlist = { id: string; name: string };

export default function Page() {
  const client = useQueryClient();
  const questions = useQuery({
    queryKey: ["forecast-questions"],
    queryFn: () => unwrap(api.GET("/forecasts/questions" as never)) as Promise<Question[]>,
  });
  const forecasts = useQuery({
    queryKey: ["forecasts"],
    queryFn: () => unwrap(api.GET("/forecasts" as never)) as Promise<Forecast[]>,
  });
  const scores = useQuery({
    queryKey: ["forecast-scores"],
    queryFn: () => unwrap(api.GET("/forecasts/scores" as never)) as Promise<Score[]>,
  });
  const reliability = useQuery({
    queryKey: ["forecast-reliability"],
    queryFn: () => unwrap(api.GET("/forecasts/reliability" as never)) as Promise<{ predicted: number; outcome: number }[]>,
  });
  const scenarios = useQuery({
    queryKey: ["scenarios"],
    queryFn: () => unwrap(api.GET("/scenarios" as never)) as Promise<Scenario[]>,
  });
  const watchlists = useQuery({
    queryKey: ["watchlists"],
    queryFn: () => unwrap(api.GET("/watchlists" as never)) as Promise<Watchlist[]>,
  });
  const watch = useMutation({
    mutationFn: (payload: { scenarioId: string; watchlistId: string }) =>
      unwrap(
        api.POST("/scenarios/{scenario_id}/watch" as never, {
          params: { path: { scenario_id: payload.scenarioId } },
          body: { watchlist_id: payload.watchlistId, indicator_index: 0 },
        } as never),
      ),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["watchlists"] }),
  });

  return (
    <div className="grid h-full grid-cols-1 gap-3 overflow-y-auto p-3 xl:grid-cols-2">
      <Panel title="Questions suivies">
        <ul className="space-y-2 p-3 text-xs">
          {(questions.data ?? []).map((q) => {
            const live = (forecasts.data ?? []).find((f) => f.question_id === q.id);
            return (
              <li key={q.id} className="rounded-lg border border-line p-2">
                <p>{q.title}</p>
                <p className="mt-1 font-mono text-faint">
                  {q.country_code} · {q.horizon_days} j
                  {live?.forecastable
                    ? ` · p=${((live.probability ?? 0) * 100).toFixed(0)} % · ${live.model}`
                    : " · non prévisible"}
                </p>
                {live?.forecastable && (
                  <div className="mt-2 h-2 rounded bg-raised">
                    <div
                      className="relative h-2 rounded bg-cyan/30"
                      style={{
                        marginLeft: `${Math.round((live.interval_low ?? live.probability ?? 0) * 100)}%`,
                        width: `${Math.max(4, Math.round(((live.interval_high ?? live.probability ?? 0) - (live.interval_low ?? live.probability ?? 0)) * 100))}%`,
                      }}
                    >
                      <span
                        className="absolute top-0 h-2 w-1 bg-cyan"
                        style={{ left: "50%" }}
                      />
                    </div>
                  </div>
                )}
                {live?.details?.note && <p className="mt-1 text-amber">{live.details.note}</p>}
              </li>
            );
          })}
        </ul>
      </Panel>
      <Panel title="Scores Brier et fiabilité">
        <div className="space-y-2 p-3 text-xs">
          {(scores.data ?? []).length === 0 && <Empty>Pas encore de backtest.</Empty>}
          {(scores.data ?? []).map((s) => (
            <p key={`${s.question_id}-${s.model}`} className="flex justify-between">
              <span>
                {s.question_id} · {s.model}
                {s.reference ? " (référence)" : ""}
              </span>
              <span className="font-mono">{s.brier?.toFixed(3) ?? "—"}</span>
            </p>
          ))}
          <p className="pt-2 text-muted">Diagramme de fiabilité : {(reliability.data ?? []).length} points</p>
        </div>
      </Panel>
      <Panel title="Scénarios Foresight" className="xl:col-span-2">
        <div className="grid gap-2 p-3 md:grid-cols-3">
          {(scenarios.data ?? []).map((s) => (
            <article key={s.id} className="rounded-lg border border-line p-3 text-xs">
              <div className="mb-1 flex gap-1">
                <Badge>{s.kind}</Badge>
                <Badge tone="amber">{s.verdict ?? "hypothèse"}</Badge>
              </div>
              <h3 className="text-sm">{s.title}</h3>
              <p className="mt-1 text-muted">{s.narrative}</p>
              <p className="mt-1 font-mono">
                {((s.probability_low ?? 0) * 100).toFixed(0)}–{((s.probability_high ?? 0) * 100).toFixed(0)} %
              </p>
              <ul className="mt-2 space-y-1">
                {s.indicators.map((ind) => (
                  <li key={ind.name} className="text-cyan">
                    {ind.name} · {ind.threshold}
                  </li>
                ))}
              </ul>
              <Button
                className="mt-2"
                onClick={() => {
                  const first = watchlists.data?.[0];
                  if (first) watch.mutate({ scenarioId: s.id, watchlistId: first.id });
                }}
              >
                Surveiller cet indicateur
              </Button>
            </article>
          ))}
        </div>
      </Panel>
    </div>
  );
}
