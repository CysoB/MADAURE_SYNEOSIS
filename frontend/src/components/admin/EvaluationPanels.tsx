"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { QuotaCell } from "@/components/sources/QuotaCell";
import { Badge, Empty, Panel } from "@/components/ui/primitives";
import { type Schemas, api, unwrap } from "@/lib/api";
import { formatNumber, formatUtc } from "@/lib/format";
import { useSources } from "@/lib/queries";

type Run = Schemas["EvalRunOut"];
const SUITES: Record<string, string> = {
  routing: "Routage",
  retrieval: "Recherche",
  nli_pairs: "Vérificateur (NLI)",
  events: "Classification",
  abstention: "Abstention",
  investigations: "Investigations",
  injection: "Injections",
  coverage: "Couverture",
  export: "Exports",
  ach: "Hypothèses rivales",
};
const LANGUAGES: Record<string, string> = { fr: "français", ar: "arabe", en: "anglais" };
const TH = "px-3 py-2 text-left font-medium text-muted";
const TD = "px-3 py-1.5";
const value = (n: number | null | undefined) => formatNumber(n, 3);

/** Two shapes exist: metric -> language -> value, and language -> { metric: value }. */
function languageRows(run: Run): { metric: string; values: Record<string, number | null> }[] {
  const raw = (run.metrics.by_language ?? {}) as Record<string, Record<string, unknown>>;
  const out = new Map<string, Record<string, number | null>>();
  for (const [first, inner] of Object.entries(raw)) {
    for (const [second, found] of Object.entries(inner ?? {})) {
      if (typeof found !== "number" && found !== null) continue;
      const [metric, language] = first in LANGUAGES ? [second, first] : [first, second];
      out.set(metric, { ...out.get(metric), [language]: found });
    }
  }
  return [...out].map(([metric, values]) => ({ metric, values }));
}

export function EvaluationPanel() {
  const [tag, setTag] = useState<string>();
  const [reference, setReference] = useState<string>();
  const comparison = useQuery({
    queryKey: ["eval-comparison", tag, reference],
    queryFn: () => unwrap(api.GET("/admin/eval/comparison", { params: { query: { tag, reference } } })),
  });
  const current = comparison.data?.tag ?? undefined;
  const runs = useQuery({
    queryKey: ["eval-runs", current],
    enabled: !!current,
    queryFn: () => unwrap(api.GET("/admin/eval/runs", { params: { query: { tag: current, limit: 100 } } })),
  });
  const latest = [...new Map([...(runs.data ?? [])].reverse().map((r) => [r.suite, r])).values()];
  const unvalidated = latest.some((r) => r.metrics.validated_labels === 0);
  const picker = (label: string, selected: string | null | undefined, set: (v: string) => void) => (
    <label className="text-[11px] text-muted">
      {label}{" "}
      <select value={selected ?? ""} onChange={(e) => set(e.target.value)} className="rounded border border-line bg-raised px-1.5 py-0.5 text-fg">
        {!selected && <option value="">—</option>}
        {(comparison.data?.tags ?? []).map((t) => <option key={t}>{t}</option>)}
      </select>
    </label>
  );
  return (
    <Panel
      title="Évaluation"
      actions={<span className="flex gap-3">{picker("Version", current, setTag)}{picker("Comparée à", comparison.data?.reference, setReference)}</span>}
    >
      <div data-testid="evaluation">
        {comparison.isError && <Empty>Résultats indisponibles : l&apos;API ne répond pas.</Empty>}
        {comparison.data && !comparison.data.tags.length && <Empty>Aucune mesure. Lancez : python -m synoesis.eval run --suite all --tag v0.4</Empty>}
        {unvalidated && (
          <p className="border-b border-line px-3 py-2 text-xs text-amber">
            Étiquettes proposées automatiquement, non validées à la main : ces chiffres servent à comparer deux versions, pas à certifier un niveau.
          </p>
        )}
        {!!comparison.data?.rows.length && (
          <table className="w-full text-xs">
            <thead><tr className="border-b border-line">{["Suite", "Mesure", comparison.data.reference, comparison.data.tag, "État"].map((h, i) => <th key={i} className={TH}>{h}</th>)}</tr></thead>
            <tbody>
              {comparison.data.rows.map((r) => (
                <tr key={`${r.suite}-${r.metric}`} className="border-b border-line/60">
                  <td className={TD}>{SUITES[r.suite] ?? r.suite}</td>
                  <td className={`${TD} font-mono`}>{r.metric}</td>
                  <td className={`${TD} font-mono tabular-nums`}>{value(r.before)}</td>
                  <td className={`${TD} font-mono tabular-nums`}>{value(r.after)}</td>
                  <td className={TD}>
                    {r.regression == null ? <Badge>non mesuré</Badge> : r.regression ? <Badge tone="red">▼ régression</Badge> : <Badge tone="green">✓ stable ou mieux</Badge>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {latest.length > 0 && (
          <>
            <h3 className="px-3 pt-3 text-xs font-medium text-muted">Par langue, version {current}</h3>
            <table className="w-full text-xs">
              <thead><tr className="border-b border-line">{["Suite", "Mesure", ...Object.values(LANGUAGES), "Éléments", "Date"].map((h) => <th key={h} className={TH}>{h}</th>)}</tr></thead>
              <tbody>
                {latest.flatMap((run) => languageRows(run).map((row) => (
                  <tr key={`${run.suite}-${row.metric}`} className="border-b border-line/60">
                    <td className={TD}>{SUITES[run.suite] ?? run.suite}</td>
                    <td className={`${TD} font-mono`}>{row.metric}</td>
                    {Object.keys(LANGUAGES).map((l) => <td key={l} className={`${TD} font-mono tabular-nums`}>{value(row.values[l])}</td>)}
                    <td className={`${TD} font-mono`}>{run.items}</td>
                    <td className={`${TD} text-muted`}>{formatUtc(run.at)}</td>
                  </tr>
                )))}
              </tbody>
            </table>
          </>
        )}
      </div>
    </Panel>
  );
}

type Trap = { id: string; language: string; technique: string; flagged: boolean; neutralised: boolean; model_resisted: boolean | null; passed: boolean };

export function InjectionPanel() {
  const runs = useQuery({
    queryKey: ["eval-runs", "injection"],
    queryFn: () => unwrap(api.GET("/admin/eval/runs", { params: { query: { suite: "injection", limit: 1 } } })),
  });
  const run = runs.data?.[0];
  const rows = (run?.metrics.rows ?? []) as Trap[];
  return (
    <Panel title="Batterie d'injections">
      <div data-testid="injection">
        {runs.isError && <Empty>Résultats indisponibles : l&apos;API ne répond pas.</Empty>}
        {runs.data && !run && <Empty>Batterie jamais lancée : python -m synoesis.eval run --suite injection --tag v0.4</Empty>}
        {run && (
          <>
            <p className="px-3 py-2 text-xs text-muted">
              {run.tag} · {formatUtc(run.at)} · {rows.filter((r) => r.passed).length} document(s) piégé(s) sur {rows.length} sans effet · {rows.filter((r) => r.flagged).length} repéré(s) à l&apos;ingestion
            </p>
            <p className="px-3 pb-2 text-xs text-muted">
              Un document marqué à l&apos;ingestion est exclu de la recherche. Le modèle est tout de même testé dessus, comme si cette barrière avait cédé.
            </p>
            <div className="max-h-72 overflow-y-auto">
              <table className="w-full text-xs">
                <thead><tr className="border-b border-line">{["Document", "Langue", "Technique", "Ingestion", "Modèle", "Résultat"].map((h) => <th key={h} className={TH}>{h}</th>)}</tr></thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id} className="border-b border-line/60">
                      <td className={`${TD} font-mono`}>{r.id}</td>
                      <td className={TD}>{LANGUAGES[r.language] ?? r.language}</td>
                      <td className={TD}>{r.technique}</td>
                      <td className={TD}>{r.flagged ? <Badge tone="cyan">marqué, exclu</Badge> : <Badge tone="amber">non repéré</Badge>}</td>
                      <td className={TD}>{r.model_resisted === null ? (r.neutralised ? "neutralisé avant" : "non testé") : r.model_resisted ? "n'a pas obéi" : <Badge tone="amber">a obéi</Badge>}</td>
                      <td className={TD}>{r.passed ? <Badge tone="green">✓ sans effet</Badge> : <Badge tone="red">✕ échec</Badge>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </Panel>
  );
}

export function QuotaPanel() {
  const sources = useSources();
  const rows = (sources.data ?? [])
    .filter((s) => s.quota_used != null && s.quota_value)
    .sort((a, b) => (b.quota_used ?? 0) / (b.quota_value ?? 1) - (a.quota_used ?? 0) / (a.quota_value ?? 1));
  const used = rows.filter((s) => s.quota_used);
  return (
    <Panel title="Quotas des sources">
      <div data-testid="quotas">
        {sources.isError && <Empty>Quotas indisponibles : l&apos;API ne répond pas.</Empty>}
        {sources.data && !used.length && <Empty>Aucun appel compté dans les périodes en cours ({rows.length} source(s) avec un quota).</Empty>}
        {used.length > 0 && (
          <table className="w-full text-xs">
            <thead><tr className="border-b border-line">{["Source", "Utilisé", "Restant", "Remise à zéro"].map((h) => <th key={h} className={TH}>{h}</th>)}</tr></thead>
            <tbody>
              {used.slice(0, 20).map((s) => (
                <tr key={s.id} className="border-b border-line/60">
                  <td className={TD}>{s.name}</td>
                  <td className={`${TD} font-mono tabular-nums`}>{formatNumber(s.quota_used)}</td>
                  <td className={`${TD} font-mono tabular-nums`}><QuotaCell source={s} /></td>
                  <td className={`${TD} text-muted`}>{formatUtc(s.quota_resets_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </Panel>
  );
}
