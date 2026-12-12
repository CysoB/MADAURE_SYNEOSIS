"use client";

import { useQuery } from "@tanstack/react-query";
import { BarChart } from "echarts/charts";
import { GridComponent, LegendComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useMemo, useRef } from "react";

import { KpiTile } from "@/components/ui/kpi";
import { Badge, Empty, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";
import { formatNumber } from "@/lib/format";

echarts.use([BarChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer]);

function TokensChart({ days }: { days: { day: string; input_tokens: number; output_tokens: number }[] }) {
  const el = useRef<HTMLDivElement>(null);
  const series = useMemo(() => {
    const byDay = new Map<string, [number, number]>();
    for (const d of days) {
      const [i, o] = byDay.get(d.day) ?? [0, 0];
      byDay.set(d.day, [i + d.input_tokens, o + d.output_tokens]);
    }
    return [...byDay.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [days]);
  useEffect(() => {
    if (!el.current) return;
    const chart = echarts.init(el.current);
    chart.setOption({
      grid: { left: 48, right: 12, top: 28, bottom: 24 },
      legend: { textStyle: { color: "#8A9BB4" }, top: 0 },
      tooltip: { trigger: "axis", backgroundColor: "#0A0F1B", borderColor: "rgba(34,211,238,0.35)", textStyle: { color: "#E6EDF7" } },
      xAxis: { type: "category", data: series.map(([d]) => d), axisLabel: { color: "#8A9BB4" } },
      yAxis: { type: "value", axisLabel: { color: "#8A9BB4" }, splitLine: { lineStyle: { color: "rgba(34,211,238,0.08)" } } },
      series: [
        { name: "Entrée", type: "bar", stack: "t", data: series.map(([, v]) => v[0]), itemStyle: { color: "#22D3EE" } },
        { name: "Sortie", type: "bar", stack: "t", data: series.map(([, v]) => v[1]), itemStyle: { color: "#8B5CF6" } },
      ],
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(el.current);
    return () => {
      observer.disconnect();
      chart.dispose();
    };
  }, [series]);
  return <div ref={el} className="h-56 w-full" />;
}

export default function Page() {
  const usage = useQuery({ queryKey: ["llm-usage"], queryFn: () => unwrap(api.GET("/admin/llm-usage")), refetchInterval: 30_000 });
  const traces = useQuery({
    queryKey: ["traces"],
    queryFn: () => unwrap(api.GET("/admin/traces", { params: { query: { limit: 150 } } })),
    refetchInterval: 30_000,
  });
  const u = usage.data;
  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto p-3">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <KpiTile label="Jetons aujourd'hui" value={u?.used_today ?? null} unit="jetons" definition="Somme des jetons LLM (entrée + sortie) depuis minuit UTC." />
        <KpiTile
          label="Budget quotidien restant"
          value={u ? Math.max(u.daily_budget - u.used_today, 0) : null}
          unit="jetons"
          definition="LLM_DAILY_TOKEN_BUDGET moins la consommation du jour ; l'extraction s'arrête en dessous du seuil."
        />
        <KpiTile label="Réponses 429 (7 j)" value={u?.rate_limited_7d ?? null} unit="appels" definition="Appels refusés par le fournisseur pour limite de débit." />
        <KpiTile
          label="TTFT client médian"
          value={u?.client_ttft_p50_ms ?? null}
          unit="ms"
          definition="Délai du premier jeton mesuré dans le navigateur (réseau et rendu inclus)."
        />
      </div>
      <Panel title="Jetons LLM par jour">
        {u?.days.length ? <TokensChart days={u.days} /> : <Empty>Aucun appel LLM enregistré.</Empty>}
      </Panel>
      <Panel title="Détail par modèle et usage">
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="text-left text-[10px] text-faint uppercase">
              <tr className="border-b border-line">
                {["Jour", "Modèle", "Usage", "Appels", "Jetons", "Latence p50/p95", "TTFT p50", "429", "Erreurs"].map((h) => (
                  <th key={h} className="px-3 py-2 font-medium">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="font-mono">
              {(u?.days ?? []).map((d) => (
                <tr key={`${d.day}-${d.model}-${d.purpose}`} className="border-b border-line/60">
                  <td className="px-3 py-1">{d.day}</td>
                  <td className="px-3 py-1">{d.model}</td>
                  <td className="px-3 py-1">{d.purpose}</td>
                  <td className="px-3 py-1">{d.calls}</td>
                  <td className="px-3 py-1">{formatNumber(d.input_tokens + d.output_tokens)}</td>
                  <td className="px-3 py-1">
                    {formatNumber(d.latency_p50_ms)} / {formatNumber(d.latency_p95_ms)} ms
                  </td>
                  <td className="px-3 py-1">{formatNumber(d.ttft_p50_ms)} ms</td>
                  <td className="px-3 py-1">{d.rate_limited ? <Badge tone="amber">{d.rate_limited}</Badge> : 0}</td>
                  <td className="px-3 py-1">{d.errors ? <Badge tone="red">{d.errors}</Badge> : 0}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      <Panel title="Traces récentes (exportateur JSONL)">
        {traces.data?.length ? (
          <table className="w-full text-xs">
            <tbody className="font-mono">
              {traces.data.map((t) => (
                <tr key={`${t.trace_id}-${t.span_id}`} className="border-b border-line/60">
                  <td className="px-3 py-1 text-faint">{t.start.slice(0, 19).replace("T", " ")} UTC</td>
                  <td className="px-3 py-1">{t.name}</td>
                  <td className="px-3 py-1 text-muted">{t.service}</td>
                  <td className="px-3 py-1 text-right">{formatNumber(t.duration_ms, 1)} ms</td>
                  <td className="px-3 py-1">{t.status === "ERROR" ? <Badge tone="red">erreur</Badge> : <Badge>ok</Badge>}</td>
                  <td className="px-3 py-1 text-faint">{t.trace_id?.slice(0, 12)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Empty>Aucune trace locale (Langfuse actif, ou rien d&apos;exécuté).</Empty>
        )}
      </Panel>
    </div>
  );
}
