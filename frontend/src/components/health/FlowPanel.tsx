"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { SHARES } from "@/components/flow/labels";
import { Badge, Panel, type Tone } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";
import { formatNumber } from "@/lib/format";

type Stage = { name: string; label: string; waiting: number | null; in_hour: number | null; out_hour: number | null; state: string; reason: string; failed: number };
type Flow = {
  stages: Stage[]; backlog: number; held: number; to_analyse_hour: number; analysed_hour: number; hours_to_clear: number | null;
  shares: { group: string; set: number; real: number | null }[]; waits: Record<string, number>;
  collect: { slowed?: number; due?: number }; advice: { sentence: string } | null;
};
const TONES: Record<string, Tone> = { travaille: "green", "à jour": "green", attend: "cyan", "en pause": "muted", arrêté: "amber", erreur: "red" };

/** Each stage with its queue, what goes in and out of it, and why it waits. */
export function FlowPanel() {
  const flow = useQuery({ queryKey: ["flow-health"], queryFn: () => unwrap(api.GET("/flow/health")) as Promise<unknown> as Promise<Flow>, refetchInterval: 15_000 });
  const f = flow.data;
  const names = Object.fromEntries(SHARES);
  const waits = Object.entries(f?.waits ?? {}), longest = Math.max(1, ...waits.map(([, s]) => s));
  return (
    <div className="grid items-start gap-3 lg:grid-cols-3" data-testid="flow-health">
      <Panel title="Ingestion, étape par étape" className="lg:col-span-2" actions={<Link href="/admin/ingestion" className="text-[11px] text-cyan hover:underline">Régler</Link>}>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="text-left text-[11px] text-muted"><tr className="border-b border-line"><th className="px-3 py-2 font-medium">Étape</th>{["En file", "Entrés /h", "Sortis /h"].map((h) => <th key={h} className="px-2 py-2 text-right font-medium">{h}</th>)}<th className="px-3 py-2 font-medium">État</th></tr></thead>
            <tbody>
              {f?.stages.map((s) => (
                <tr key={s.name} className="border-b border-line/50">
                  <td className="px-3 py-1.5">{s.label}</td>
                  {[s.waiting, s.in_hour, s.out_hour].map((n, i) => <td key={i} className="px-2 py-1.5 text-right font-mono tabular-nums">{formatNumber(n)}</td>)}
                  <td className="px-3 py-1.5"><Badge tone={TONES[s.state] ?? "muted"}>{s.state}</Badge>{s.reason && s.reason !== s.state && <span className="ml-1.5 text-[11px] text-muted">{s.reason}</span>}{s.failed > 0 && <span className="ml-1.5 text-[11px] text-amber">{s.failed} en erreur</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {f && (
          <p className="px-3 py-2 text-xs text-muted">
            File : <span className="font-mono text-fg">{formatNumber(f.backlog)}</span>. {f.backlog === 0 ? "Rien n’attend." : f.hours_to_clear === null ? "Elle ne se vide pas au rythme de la dernière heure." : `Vidée en ${formatNumber(f.hours_to_clear, 1)} h au rythme de la dernière heure.`}
            {f.held > 0 && ` ${formatNumber(f.held)} articles gardés en métadonnées, non analysés.`}
            {!!f.collect.slowed && ` ${f.collect.slowed} sources ralenties le temps du retard.`}
          </p>
        )}
        {f?.advice && <p className="m-3 mt-0 rounded-md border border-amber/40 bg-amber/10 px-2 py-1.5 text-xs text-amber">Réglage le plus utile : {f.advice.sentence} Rien n’est changé sans vous.</p>}
      </Panel>
      <div className="space-y-3">
        <Panel title="Temps de calcul, dernière heure">
          <table className="w-full text-xs">
            <thead className="text-left text-[11px] text-muted"><tr className="border-b border-line"><th className="px-3 py-2 font-medium">Groupe</th><th className="px-2 py-2 text-right font-medium">Réelle</th><th className="px-3 py-2 text-right font-medium">Réglée</th></tr></thead>
            <tbody>{f?.shares.map((s) => <tr key={s.group} className="border-b border-line/50"><td className="px-3 py-1.5">{names[s.group] ?? s.group}</td><td className="px-2 py-1.5 text-right font-mono tabular-nums">{s.real === null ? "—" : `${s.real} %`}</td><td className="px-3 py-1.5 text-right font-mono text-muted tabular-nums">{s.set} %</td></tr>)}</tbody>
          </table>
        </Panel>
        <Panel title="Attentes, dernière heure">
          <ul className="space-y-1.5 p-3 text-xs">
            {!waits.length && <li className="text-muted">Aucune étape n’a attendu.</li>}
            {waits.map(([reason, s]) => <li key={reason}><span className="flex justify-between gap-2"><span>{reason}</span><span className="font-mono tabular-nums">{formatNumber(s / 60, 1)} min</span></span><span className="mt-0.5 block h-1 rounded-full bg-cyan/60" style={{ width: `${Math.max(2, (100 * s) / longest)}%` }} aria-hidden /></li>)}
          </ul>
        </Panel>
      </div>
    </div>
  );
}
