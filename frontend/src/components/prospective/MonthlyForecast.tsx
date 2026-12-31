"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Badge, Empty, Panel } from "@/components/ui/primitives";
import { api, type Schemas, unwrap } from "@/lib/api";
import { formatNumber } from "@/lib/format";

type Report = Schemas["MonthlyReport"];
type Month = Schemas["MonthlyForecast"];
type Score = Schemas["MonthlyScore"];
const HORIZON = ["", "1 mois", "2 mois", "3 mois"];
const percent = (p: number | null | undefined) => (p == null ? "—" : p < 0.01 ? "< 1 %" : p > 0.99 ? "> 99 %" : `${formatNumber(100 * p)} %`);
const TH = "px-2 py-1 text-left font-medium text-muted";
const TD = "px-2 py-1 align-top";

/** Predicted against observed frequency. On the diagonal, the probabilities mean what they say. */
function Reliability({ rows, horizon }: { rows: Schemas["ReliabilityBin"][]; horizon: number }) {
  const mine = rows.filter((r) => r.horizon === horizon);
  const at = (v: number) => 8 + v * 144;
  return (
    <figure className="w-44">
      <figcaption className="text-[11px] text-muted">À {HORIZON[horizon]}</figcaption>
      <svg viewBox="0 0 160 176" role="img" aria-label={`Fiabilité à ${HORIZON[horizon]} : ${mine.map((r) => `prévu ${percent(r.predicted)}, observé ${percent(r.observed)}`).join(" ; ")}`}>
        <rect x="8" y="8" width="144" height="144" fill="none" className="stroke-line" />
        <line x1="8" y1="152" x2="152" y2="8" className="stroke-line-strong" strokeDasharray="3 3" />
        <polyline fill="none" strokeWidth="2" className="stroke-cyan" points={mine.map((r) => `${at(r.predicted)},${160 - at(r.observed)}`).join(" ")} />
        {mine.map((r, i) => (
          <circle key={i} cx={at(r.predicted)} cy={160 - at(r.observed)} r="4" className="fill-cyan stroke-surface-solid" strokeWidth="2">
            <title>{`Prévu ${percent(r.predicted)}, observé ${percent(r.observed)}, ${r.n} mois`}</title>
          </circle>
        ))}
        <text x="8" y="168" className="fill-muted text-[9px]">prévu 0 %</text>
        <text x="152" y="168" textAnchor="end" className="fill-muted text-[9px]">100 %</text>
      </svg>
    </figure>
  );
}

function Resolved({ who, score }: { who: string; score: Score }) {
  return (
    <p className="text-[11px] text-muted">
      {who} :{" "}
      {score.resolved === 0
        ? "aucun mois encore vérifiable, UCDP n’a pas publié les faits."
        : `${score.resolved} mois vérifié(s), Brier ${formatNumber(score.brier ?? 0, 3)}, CRPS ${formatNumber(score.crps ?? 0, 1)}`}
    </p>
  );
}

function Months({ rows }: { rows: Month[] }) {
  if (!rows.length) return <p className="text-xs text-muted">Aucune prévision enregistrée pour les mois à venir.</p>;
  return (
    <table className="w-full text-xs">
      <thead><tr><th className={TH}>Mois</th><th className={TH}>Probabilité</th><th className={TH}>Morts attendues</th></tr></thead>
      <tbody className="tabular-nums">
        {rows.map((m) => (
          <tr key={m.month}>
            <td className={`${TD} font-mono`}>{m.month.slice(0, 7)}</td>
            <td className={TD}><span className="font-mono">{percent(m.probability)}</span> <span className="text-muted">{m.term}</span></td>
            <td className={TD}>
              <span className="font-mono">{formatNumber(m.expected ?? 0)}</span>
              {m.interval && (m.calibrated ? <span className="text-muted"> ({formatNumber(m.interval[0])} à {formatNumber(m.interval[1])}, 9 fois sur 10)</span> : <span className="block text-[10px] text-amber">intervalle non calibré</span>)}
              {m.model && <span className="block text-[10px] text-faint">{m.model}</span>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Country({ row }: { row: Report["countries"][number] }) {
  return (
    <section className="space-y-2 rounded-lg border border-line p-3" data-testid="monthly-country">
      <h3 className="font-mono text-sm">{row.country_code}</h3>
      <div className="grid gap-3 md:grid-cols-2">
        <div className="space-y-1"><h4 className="text-xs font-medium">SYNOESIS</h4><Months rows={row.synoesis} /><Resolved who="SYNOESIS" score={row.synoesis_score} /></div>
        <div className="space-y-1"><h4 className="text-xs font-medium">VIEWS</h4><Months rows={row.views} /><Resolved who="VIEWS" score={row.views_score} /></div>
      </div>
      {row.backtest.length > 0 && (
        <details className="text-xs">
          <summary className="cursor-pointer text-muted">Test sur le passé de ce pays</summary>
          <table className="mt-1 w-full tabular-nums">
            <thead><tr><th className={TH}>Horizon</th><th className={TH}>Mois testés</th><th className={TH}>Climatologie, Brier / CRPS</th><th className={TH}>Ensemble, Brier / CRPS</th><th className={TH}>Intervalle à 90 %</th><th className={TH}>Émis</th></tr></thead>
            <tbody>
              {row.backtest.map((b) => (
                <tr key={b.horizon} className="border-t border-line/60">
                  <td className={TD}>{HORIZON[b.horizon]}</td><td className={`${TD} font-mono`}>{b.n}</td>
                  {["climatology", "ensemble"].map((m) => <td key={m} className={`${TD} font-mono`}>{formatNumber(b.scores[m]?.brier, 3)} / {formatNumber(b.scores[m]?.crps, 1)}</td>)}
                  <td className={`${TD} font-mono`}>{b.coverage_90 == null ? "non mesuré" : `couvre ${percent(b.coverage_90)}`}</td>
                  <td className={TD}>{b.issued ? <Badge tone="green">ensemble</Badge> : <Badge>climatologie</Badge>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </section>
  );
}

/** Our past months are computed again today; those of VIEWS were published before the facts. */
export function ReplayedNotice() {
  return (
    <p className="flex flex-wrap items-center gap-2 text-xs text-muted" data-testid="replayed-notice">
      <Badge tone="amber">rejouée, non équitable</Badge>
      Les mois passés de SYNOESIS sont recalculés après coup, ceux de VIEWS ont été publiés avant les faits. Leurs scores ne désignent donc pas de gagnant.
    </p>
  );
}

export function MonthlyForecastPanel() {
  const [all, setAll] = useState(false);
  const data = useQuery({ queryKey: ["forecast-monthly"], queryFn: () => unwrap(api.GET("/forecasts/monthly")) });
  const report = data.data;
  const models = Object.entries(report?.overall ?? {}).sort((a, b) => a[1].brier - b[1].brier);
  return (
    <Panel title="Mois à venir · SYNOESIS et VIEWS sur la même question" className="min-h-min">
      <div className="space-y-3 p-3" data-testid="monthly-forecast">
        {data.isError && <Empty>Prévisions mensuelles indisponibles : l’API ne répond pas.</Empty>}
        {report && (
          <>
            <p className="text-xs text-muted">{report.definition}</p>
            <ReplayedNotice />
            {!report.run && <Empty>Aucun cycle mensuel n’a encore tourné.</Empty>}
            {report.run && (
              <p className="text-xs text-muted">
                Le modèle appris n’est émis que là où il a battu la climatologie du pays sur les mois passés (depuis {report.scored_from}) ; ailleurs, la climatologie est émise et le dit.
                Recherche de formes semblables (Shape Finder) : {report.shape_finder === "kept" ? "gardée, elle améliore l’ensemble" : "écartée, elle n’améliore pas l’ensemble"}.
              </p>
            )}
            {report.reliability.length > 0 && (
              <div className="flex flex-wrap gap-6">
                {[1, 2, 3].map((h) => <Reliability key={h} rows={report.reliability} horizon={h} />)}
                {models.length > 0 && (
                  <table className="self-start text-xs tabular-nums">
                    <thead><tr><th className={TH}>Modèle</th><th className={TH}>Brier</th><th className={TH}>CRPS</th></tr></thead>
                    <tbody>{models.map(([name, s]) => <tr key={name} className="border-t border-line/60"><td className={TD}>{name}</td><td className={`${TD} font-mono`}>{formatNumber(s.brier, 4)}</td><td className={`${TD} font-mono`}>{formatNumber(s.crps, 1)}</td></tr>)}</tbody>
                  </table>
                )}
              </div>
            )}
            {(all ? report.countries : report.countries.slice(0, 3)).map((c) => <Country key={c.country_code} row={c} />)}
            {report.countries.length > 3 && <button className="text-xs text-cyan" onClick={() => setAll((v) => !v)}>{all ? "Réduire" : `Voir les ${report.countries.length} pays`}</button>}
          </>
        )}
      </div>
    </Panel>
  );
}
