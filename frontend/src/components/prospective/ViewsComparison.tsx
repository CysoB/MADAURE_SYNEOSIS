"use client";

import { useQuery } from "@tanstack/react-query";

import { ReplayedNotice } from "@/components/prospective/MonthlyForecast";
import { Empty, ExternalLink, Panel } from "@/components/ui/primitives";
import { type Schemas, api, unwrap } from "@/lib/api";
import { formatNumber } from "@/lib/format";

const percent = (p: number | null | undefined) => {
  if (p == null) return "non calculée";
  // Neither system can be certain: a rounded 0 % or 100 % would say so.
  if (p < 0.01) return "< 1 %";
  if (p > 0.99) return "> 99 %";
  return `${formatNumber(100 * p)} %`;
};

function Resolved({ rows }: { rows: Schemas["Resolution"][] }) {
  if (!rows.length) return <p className="text-muted">Aucune prévision encore vérifiable.</p>;
  const mean = rows.reduce((sum, r) => sum + r.brier, 0) / rows.length;
  return <p>Brier moyen <span className="font-mono">{formatNumber(mean, 3)}</span> sur {rows.length} prévision(s) vérifiée(s)</p>;
}

/** Two systems and two different questions: shown side by side, never merged. */
export function ViewsComparison() {
  const data = useQuery({ queryKey: ["views-comparison"], queryFn: () => unwrap(api.GET("/forecasts/comparison")) });
  return (
    <Panel title="SYNOESIS et VIEWS côte à côte" className="min-h-min">
      <div className="space-y-3 p-3 text-xs" data-testid="views-comparison">
        <p className="text-muted">
          Les deux systèmes ne répondent pas à la même question : leurs probabilités ne se soustraient pas. L&apos;écart mesuré porte sur le score de Brier de chacun
          (0 : parfait), une fois les faits connus.
        </p>
        <ReplayedNotice />
        {data.isError && <Empty>Comparaison indisponible : l&apos;API ne répond pas.</Empty>}
        {data.data?.length === 0 && <Empty>Aucun pays suivi.</Empty>}
        {(data.data ?? []).map((row) => (
          <section key={row.country_code} className="grid gap-2 rounded-lg border border-line p-3 md:grid-cols-2">
            <h3 className="font-mono text-sm md:col-span-2">{row.country_code}</h3>
            <div className="space-y-1.5">
              <h4 className="font-medium text-cyan">SYNOESIS · événements à court terme</h4>
              {row.synoesis.length === 0 && <p className="text-muted">Aucune prévision émise.</p>}
              {row.synoesis.map((f) => (
                <p key={f.id}>
                  <span className="font-mono">{f.forecastable ? percent(f.probability) : "non prévisible"}</span> · {row.synoesis_titles[f.question_id]}
                </p>
              ))}
              <Resolved rows={row.synoesis_resolved} />
            </div>
            <div className="space-y-1.5">
              <h4 className="font-medium text-violet-text">VIEWS · mois à venir</h4>
              {row.views.length === 0 ? (
                <p className="text-muted">Aucune prévision VIEWS enregistrée pour ce pays.</p>
              ) : (
                <>
                  <p className="text-muted">{row.views_definition}</p>
                  <table className="w-full">
                    <thead className="text-left text-muted"><tr><th className="py-0.5 font-medium">Mois</th><th className="font-medium">Probabilité</th><th className="font-medium">Morts attendues</th></tr></thead>
                    <tbody className="font-mono tabular-nums">
                      {row.views.map((v) => (
                        <tr key={v.month}><td className="py-0.5">{v.month.slice(0, 7)}</td><td>{percent(v.probability)} <span className="font-sans text-muted">{v.term}</span></td><td>{formatNumber(v.expected_fatalities, 1)}</td></tr>
                      ))}
                    </tbody>
                  </table>
                  {row.views_source && (
                    <p className="text-muted">
                      Source : <ExternalLink href={row.views_source}>VIEWS, Hegre et al.</ExternalLink> · CC BY-SA 4.0 · <span className="font-mono">{row.views_run}</span>
                    </p>
                  )}
                </>
              )}
              <Resolved rows={row.views_resolved} />
            </div>
            <p className="text-muted md:col-span-2">
              {row.brier_gap == null
                ? "Écart non mesuré : il faut au moins une prévision vérifiée de chaque côté."
                : `Écart de Brier : ${formatNumber(Math.abs(row.brier_gap), 3)} ${row.brier_gap > 0 ? "en faveur de VIEWS" : "en faveur de SYNOESIS"}, sur des questions différentes.`}
            </p>
          </section>
        ))}
      </div>
    </Panel>
  );
}
