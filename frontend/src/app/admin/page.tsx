"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { CapacityPanel, ClassifierPanel, CoverageGroupsPanel, DisabledPanel } from "@/components/admin/OperationsPanels";
import { ConsentPanel, VariablesPanel } from "@/components/admin/VariablesPanel";
import { EvaluationPanel, InjectionPanel, QuotaPanel } from "@/components/admin/EvaluationPanels";
import { ChartPanel } from "@/components/charts/Chart";
import { tokensOption } from "@/components/charts/options";
import { KpiTile } from "@/components/ui/kpi";
import { RoutesPanel } from "@/components/health/FreshnessPanels";
import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { API_BASE, api, unwrap } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import { useUi } from "@/lib/store";

type UsageDay = { day: string; input_tokens: number; output_tokens: number };

function TokensChart({ days }: { days: UsageDay[] }) {
  const { option, table } = useMemo(() => {
    const byDay = new Map<string, { day: string; input: number; output: number }>();
    for (const d of days) {
      const row = byDay.get(d.day) ?? { day: d.day, input: 0, output: 0 };
      byDay.set(d.day, { day: d.day, input: row.input + d.input_tokens, output: row.output + d.output_tokens });
    }
    const rows = [...byDay.values()].sort((x, y) => x.day.localeCompare(y.day));
    return { option: tokensOption(rows), table: { columns: ["Jour (UTC)", "Entrée", "Sortie"], rows: rows.map((r) => [r.day, r.input, r.output]) } };
  }, [days]);
  return <ChartPanel title="Jetons LLM par jour" option={option} table={table} height={240} />;
}

function LocalModels() {
  const models = useQuery({ queryKey: ["local-models"], queryFn: () => unwrap(api.GET("/admin/models")), staleTime: Infinity });
  return (
    <Panel title="Modèles locaux">
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead><tr className="border-b border-line text-left text-muted"><th className="px-3 py-2 font-medium">Modèle</th><th className="px-3 py-2 font-medium">Usage</th><th className="px-3 py-2 font-medium">Licence</th><th className="px-3 py-2 font-medium">Mémoire ajoutée</th></tr></thead>
          <tbody>
            {(models.data ?? []).map((m) => (
              <tr key={m.name} className="border-b border-line/60">
                <td className="px-3 py-1.5 font-mono">{m.name}</td>
                <td className="px-3 py-1.5">{m.use}</td>
                <td className="px-3 py-1.5">{m.licence}{m.note && <span className="text-muted"> · {m.note}</span>}</td>
                <td className="px-3 py-1.5 font-mono">{m.memory_mb === null ? "non mesurée seule" : `${m.memory_mb} Mo`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

export default function Page() {
  const usage = useQuery({ queryKey: ["llm-usage"], queryFn: () => unwrap(api.GET("/admin/llm-usage")), refetchInterval: 30_000 });
  const traces = useQuery({
    queryKey: ["traces"],
    queryFn: () => unwrap(api.GET("/admin/traces", { params: { query: { limit: 150 } } })),
    refetchInterval: 30_000,
  });
  const u = usage.data;
  const quality = useQuery({
    queryKey: ["quality"],
    queryFn: async () => {
      const response = await fetch(`${API_BASE}/quality`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<{ notes: string; metrics: null | { classification?: { lexical_precision?: number | null; llm_precision?: number | null }; investigations?: { mean_faithfulness?: number | null; t2_zero?: { faithfulness?: number | null; removed?: { text: string; note?: string | null; missing_evidence?: string[] }[] } } } }>;
    },
  });
  const locale = useUi((s) => s.locale);
  const setLocale = useUi((s) => s.setLocale);
  return (
    <div className="h-full space-y-3 overflow-y-auto p-3">
      <Panel title="Langue">
        <div className="flex flex-wrap items-center gap-2 p-3 text-xs">
          {(["fr", "en"] as const).map((code) => (
            <Button key={code} tone={locale === code ? "primary" : "ghost"} onClick={() => setLocale(code)}>
              {code === "fr" ? "Français" : "English"}
            </Button>
          ))}
          <p className="text-muted">
            La préférence change la navigation. Les titres et citations des sources restent dans leur langue d&apos;origine.
          </p>
        </div>
      </Panel>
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
      {u?.days.length ? <TokensChart days={u.days} /> : <Panel title="Jetons LLM par jour"><Empty>Aucun appel LLM enregistré.</Empty></Panel>}
      <RoutesPanel />
      <CapacityPanel />
      <VariablesPanel />
      <ConsentPanel />
      <DisabledPanel />
      <ClassifierPanel />
      <CoverageGroupsPanel />
      <EvaluationPanel />
      <InjectionPanel />
      <QuotaPanel />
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
      <Panel title="Qualité analytique">
        <div className="space-y-1 p-3 text-xs">
          {!quality.data?.metrics && <p className="text-faint">{quality.data?.notes ?? "Évaluation en cours de lecture."}</p>}
          {quality.data?.metrics && (
            <>
              <p>Précision lexicale sur le jeu annoté : {quality.data.metrics.classification?.lexical_precision ?? "—"}</p>
              <p>Précision du modèle : {quality.data.metrics.classification?.llm_precision ?? "pas encore de lot modèle"}</p>
              <p>Fidélité moyenne des investigations : {quality.data.metrics.investigations?.mean_faithfulness ?? "—"}</p>
              {quality.data.metrics.investigations?.t2_zero && (
                <div className="space-y-1 pt-1">
                  <p>Investigation à fidélité {quality.data.metrics.investigations.t2_zero.faithfulness}. Les critères de vérification n&apos;ont pas été assouplis.</p>
                  {(quality.data.metrics.investigations.t2_zero.removed ?? []).map((claim) => (
                    <p key={claim.text} className="text-faint">
                      {claim.text} {claim.note ? `· ${claim.note}` : ""}
                      {claim.missing_evidence?.length ? ` · preuve absente : ${claim.missing_evidence.join(", ")}` : ""}
                    </p>
                  ))}
                </div>
              )}
              <p className="text-faint">{quality.data.notes}</p>
            </>
          )}
        </div>
      </Panel>
      <LocalModels />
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
