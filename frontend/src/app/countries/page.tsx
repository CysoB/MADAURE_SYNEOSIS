"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo } from "react";

import { ChartPanel } from "@/components/charts/Chart";
import { Translated } from "@/components/translation/Translated";
import { dailyOption } from "@/components/charts/options";
import { CategoryBadge } from "@/components/ui/badges";
import { ExportButtons } from "@/components/ui/Export";
import { Badge, Empty, ExternalLink, Panel } from "@/components/ui/primitives";
import { RatingBadge } from "@/components/ui/rating";
import { Skeleton } from "@/components/ui/Skeleton";
import { type Schemas, api, unwrap } from "@/lib/api";
import { formatNumber, formatUtc } from "@/lib/format";
import { ENTITY_TYPES, OWNERSHIP, category } from "@/lib/taxonomy";

type Profile = Schemas["CountryProfile"];
const DEFAULT_COUNTRY = "DZ";
const TH = "px-3 py-2 text-left font-medium text-muted";
const TD = "px-3 py-1.5";
const percent = (p: number | null | undefined) => (p == null ? "non calculée" : p > 0.99 ? "plus de 99 %" : p < 0.01 ? "moins de 1 %" : `${formatNumber(p * 100)} %`);

function Situation({ data }: { data: Profile }) {
  return (
    <Panel title="Situation récente">
      {data.recent.length === 0 && <Empty>Aucun événement vérifiable sur la période.</Empty>}
      <ul className="divide-y divide-line/60">
        {data.recent.map((e) => (
          <li key={e.id} className="space-y-1 px-3 py-2 text-sm">
            <p className="flex flex-wrap items-center gap-1.5">
              <CategoryBadge value={e.category} />
              <RatingBadge rating={e.rating} />
              {e.confirmation_level === "single_source" && <Badge tone="amber">source unique</Badge>}
              <span className="font-mono text-[11px] text-muted">{e.at ? formatUtc(e.at) : "date inconnue"}{e.place ? ` · ${e.place}` : ""}</span>
            </p>
            <p dir="auto"><a href={`/events?event=${e.id}`} className="hover:text-cyan"><Translated text={e.text} /></a></p>
            <p className="text-[11px] text-muted"><ExternalLink href={e.url}>{e.source_name}</ExternalLink> · {formatUtc(e.published_at)}</p>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Trends({ data }: { data: Profile }) {
  const { option, table, missing } = useMemo(() => {
    const rows = data.daily.map((d) => ({ day: d.day, events: d.events }));
    return {
      option: dailyOption(rows),
      table: { columns: ["Jour (UTC)", "Événements"], rows: rows.map((r) => [r.day, r.events ?? "non observé"]) },
      missing: rows.filter((r) => r.events === null).length,
    };
  }, [data.daily]);
  return (
    <ChartPanel
      title="Événements par jour, 90 jours"
      option={option}
      table={table}
      height={220}
      note={missing > 0 ? `${missing} jour(s) sans collecte : la ligne s'interrompt, ce ne sont pas des zéros.` : undefined}
    />
  );
}

function Forecasts({ data }: { data: Profile }) {
  return (
    <Panel title="Prévisions" actions={<a href={`/prospective?country=${data.code}`} className="text-xs text-cyan hover:underline">Détail</a>}>
      <div className="grid gap-px bg-line md:grid-cols-2">
        <section className="space-y-2 bg-surface-solid p-3">
          <h3 className="text-xs font-medium text-muted">SYNOESIS</h3>
          {data.synoesis.length === 0 && <p className="text-sm text-muted">Aucune prévision émise.</p>}
          {data.synoesis.map((f) => (
            <div key={f.id} className="text-sm">
              <p>{f.title}</p>
              <p className="font-mono text-xs text-muted">
                {f.forecastable ? `${percent(f.probability)}${f.term ? ` · ${f.term}` : ""}` : "non prévisible"} · échéance {formatUtc(f.resolves_at, false)}
              </p>
              {f.note && <p className="text-[11px] text-muted">{f.note}</p>}
            </div>
          ))}
        </section>
        <section className="space-y-2 bg-surface-solid p-3">
          <h3 className="text-xs font-medium text-muted">VIEWS {data.views_run && <span className="font-mono">({data.views_run})</span>}</h3>
          {data.views.length === 0 && <p className="text-sm text-muted">Aucune prévision VIEWS chargée pour ce pays.</p>}
          {data.views.map((v) => (
            <p key={v.month} className="text-sm">
              <span className="font-mono text-xs">{v.month}</span> · {percent(v.probability)}{v.term ? ` · ${v.term}` : ""}
              {v.expected_fatalities != null && <span className="text-xs text-muted"> · {formatNumber(v.expected_fatalities, 1)} morts attendus</span>}
            </p>
          ))}
          <p className="text-[11px] text-muted">{data.views_definition}</p>
        </section>
      </div>
    </Panel>
  );
}

function CountriesView() {
  const router = useRouter();
  const code = (useSearchParams().get("country") ?? DEFAULT_COUNTRY).toUpperCase();
  const list = useQuery({ queryKey: ["countries"], queryFn: () => unwrap(api.GET("/countries")) });
  const profile = useQuery({
    queryKey: ["country", code],
    queryFn: () => unwrap(api.GET("/countries/{code}", { params: { path: { code } } })),
  });
  const data = profile.data;
  return (
    <div className="h-full space-y-3 overflow-y-auto p-3" data-testid="country-profile">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-medium">{data?.name ?? code}</h1>
        <label className="text-xs text-muted">
          Pays{" "}
          <select value={code} onChange={(e) => router.replace(`/countries?country=${e.target.value}`)} className="rounded border border-line bg-raised px-2 py-1 text-fg">
            {!(list.data ?? []).some((c) => c.code === code) && <option value={code}>{code}</option>}
            {(list.data ?? []).map((c) => <option key={c.code} value={c.code}>{c.name} ({c.events})</option>)}
          </select>
        </label>
        {data && (
          <span className="text-xs text-muted">
            {formatNumber(data.documents)} documents, {formatNumber(data.events)} événements du {formatUtc(data.window_from, false)} au {formatUtc(data.window_to, false)}
          </span>
        )}
        <span className="ml-auto"><ExportButtons kind="country" id={code} /></span>
      </header>
      {profile.isLoading && <Panel><Skeleton lines={8} label="Lecture du profil" /></Panel>}
      {profile.error && <Panel><Empty>Profil indisponible pour {code}.</Empty></Panel>}
      {data && (
        <div className="grid gap-3 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
          <div className="space-y-3">
            <Situation data={data} />
            <Trends data={data} />
            <Forecasts data={data} />
            <Panel title="Scénarios et indicateurs">
              {data.scenarios.length === 0 && <Empty>Aucun scénario pour ce pays.</Empty>}
              <ul className="divide-y divide-line/60">
                {data.scenarios.map((s) => (
                  <li key={s.id} className="space-y-1 px-3 py-2 text-sm">
                    <p>{s.title}</p>
                    <p className="font-mono text-xs text-muted">
                      {s.probability_low == null || s.probability_high == null ? "probabilité non calculée" : `${percent(s.probability_low)} à ${percent(s.probability_high)}`}{s.term ? ` · ${s.term}` : ""}
                    </p>
                    <p className="text-xs text-muted">{s.narrative}</p>
                    {s.indicators.length > 0 && <ul className="list-disc pl-4 text-xs">{s.indicators.map((i) => <li key={i}>{i}</li>)}</ul>}
                  </li>
                ))}
              </ul>
            </Panel>
          </div>
          <div className="space-y-3">
            <Panel title="Lacunes">
              {data.gaps.length === 0 ? <Empty>Aucune lacune relevée.</Empty> : <ul className="list-disc space-y-1 py-3 pr-3 pl-7 text-sm">{data.gaps.map((g) => <li key={g}>{g}</li>)}</ul>}
            </Panel>
            <Panel title="Acteurs les plus cités">
              {data.actors.length === 0 && <Empty>Aucun acteur identifié.</Empty>}
              <ul className="space-y-0.5 p-2">
                {data.actors.map((a) => (
                  <li key={a.entity_id}>
                    <a href={`/graph?entity=${a.entity_id}`} className="flex items-center gap-2 rounded px-1.5 py-1 text-sm hover:bg-raised">
                      <span className="size-1.5 rounded-full" style={{ background: ENTITY_TYPES[a.kind]?.color ?? "#94A3B8" }} aria-hidden />
                      <span className="flex-1 truncate" dir="auto">{a.name}</span>
                      <span className="font-mono text-xs text-muted">{a.documents} doc.</span>
                    </a>
                  </li>
                ))}
              </ul>
            </Panel>
            <Panel title="Tendance par catégorie">
              <table className="w-full text-xs">
                <thead><tr className="border-b border-line"><th className={TH}>Catégorie</th><th className={TH}>30 jours</th><th className={TH}>30 précédents</th></tr></thead>
                <tbody>
                  {data.categories.map((c) => (
                    <tr key={c.category} className="border-b border-line/60">
                      <td className={TD}>{category(c.category).label}</td>
                      <td className={`${TD} font-mono`}>{c.last_30}</td>
                      <td className={`${TD} font-mono text-muted`}>{c.previous_30 ?? "non observé"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Panel>
            <Panel title="Sources qui couvrent le pays">
              <div className="max-h-96 overflow-auto">
                <table className="w-full text-xs">
                  <thead><tr className="border-b border-line"><th className={TH}>Source</th><th className={TH}>Contrôle</th><th className={TH}>Docs</th></tr></thead>
                  <tbody>
                    {data.sources.map((s) => (
                      <tr key={s.id} className="border-b border-line/60">
                        <td className={TD}>{s.name}<span className="block font-mono text-[10px] text-muted">{s.language ?? "langue inconnue"} · {s.reliability} · dernier {formatUtc(s.last_document_at, false)}</span></td>
                        <td className={TD}>{OWNERSHIP[s.ownership ?? "unknown"]?.label ?? s.ownership}</td>
                        <td className={`${TD} font-mono`}>{s.documents}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
          </div>
        </div>
      )}
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <CountriesView />
    </Suspense>
  );
}
