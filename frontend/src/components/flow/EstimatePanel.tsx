"use client";

import { Badge, Button, Panel } from "@/components/ui/primitives";
import type { Schemas } from "@/lib/api";
import { formatNumber, formatUtc } from "@/lib/format";

import { settingName, settingValue } from "./labels";

function Line({ name, value, tone }: { name: string; value: string; tone?: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1 text-xs">
      <dt className="text-muted">{name}</dt>
      <dd className={`font-mono tabular-nums ${tone ?? ""}`}>{value}</dd>
    </div>
  );
}

const signed = (n: number) => `${n > 0 ? "+" : ""}${formatNumber(n)}`;

export function EstimatePanel({ estimate, error, pending, onSave, onReset, saving }: {
  estimate?: Schemas["Estimate"]; error?: string; pending: boolean; onSave: () => void; onReset: () => void; saving: boolean;
}) {
  const changes = Object.entries(estimate?.changes ?? {}) as [string, [unknown, unknown]][];
  const margin = estimate?.margin_per_hour;
  return (
    <Panel title="Ce que ça change" className="lg:sticky lg:top-0">
      <div className="space-y-3 p-3" aria-live="polite" aria-busy={pending} data-testid="estimate">
        {error && <p className="rounded-md border border-red/40 bg-red/10 px-2 py-1.5 text-xs text-red" role="alert">{error}</p>}
        {estimate && (
          <>
            <dl className="divide-y divide-line/50">
              <Line name="Articles attendus" value={`${formatNumber(estimate.incoming_per_hour)} /h`} />
              <Line name="Analyse possible" value={estimate.analysis_per_hour == null ? "non mesurée" : `${formatNumber(estimate.analysis_per_hour)} /h`} />
              <Line name="Marge" value={margin == null ? "inconnue" : `${signed(margin)} /h`} tone={margin == null ? "" : margin < 0 ? "text-amber" : "text-green"} />
              <Line name="En file maintenant" value={formatNumber(estimate.waiting)} />
              <Line name="File vidée en" value={estimate.hours_to_clear == null ? "jamais à ce rythme" : `${formatNumber(estimate.hours_to_clear, 1)} h`} tone={estimate.hours_to_clear == null ? "text-amber" : ""} />
              <Line name="Mémoire au plus fort" value={estimate.memory_mb == null ? "non mesurée" : `${formatNumber(estimate.memory_mb)} / ${formatNumber(estimate.memory_budget_mb)} Mo`} />
            </dl>
            <table className="w-full text-xs">
              <caption className="pb-1 text-left text-[11px] text-muted">Fraîcheur, en minutes</caption>
              <thead className="text-left text-[11px] text-muted"><tr><th className="font-medium">Famille</th><th className="text-right font-medium">Attendue</th><th className="text-right font-medium">Cible</th></tr></thead>
              <tbody>
                {(estimate.freshness as { family: string; expected_min: number; target_min: number; tenable: boolean }[]).map((f) => (
                  <tr key={f.family}>
                    <td className="py-0.5">{f.family}</td>
                    <td className={`text-right font-mono tabular-nums ${f.tenable ? "" : "text-amber"}`}>{formatNumber(f.expected_min)}</td>
                    <td className="text-right font-mono text-muted tabular-nums">{formatNumber(f.target_min)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {estimate.warnings.map((w) => <p key={w} className="rounded-md border border-amber/40 bg-amber/10 px-2 py-1.5 text-[11px] leading-snug text-amber">{w}</p>)}
            <p className="text-[11px] leading-snug text-muted">
              {estimate.calibrated_at ? `Calculé d’après la calibration du ${formatUtc(estimate.calibrated_at)}, corrigée par le travail réel.` : "Aucune calibration sur ce poste."}
            </p>
          </>
        )}
        {changes.length > 0 && (
          <ul className="max-h-40 space-y-1 overflow-y-auto border-t border-line pt-2 text-[11px]" aria-label="Changements non appliqués">
            {changes.map(([path, [old, value]]) => (
              <li key={path}><Badge tone="cyan">{settingName(path)}</Badge> <span className="font-mono text-muted">{settingValue(old)} → </span><span className="font-mono">{settingValue(value)}</span></li>
            ))}
          </ul>
        )}
        <div className="flex gap-2 border-t border-line pt-3">
          <Button tone="primary" disabled={!changes.length || saving || !!error || pending} onClick={onSave}>{saving ? "Application…" : "Appliquer"}</Button>
          <Button tone="ghost" disabled={!changes.length && !error} onClick={onReset}>Annuler</Button>
        </div>
      </div>
    </Panel>
  );
}
