"use client";

import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { Suspense, useState } from "react";

import { EventFraming, GroupComparisons, MediaMapPanel } from "@/components/coverage/MediaMap";
import { Narratives } from "@/components/coverage/Narratives";
import { SheetEditor } from "@/components/sources/SheetEditor";
import { languageName, SideBySide as FullText, Translated, TranslationToggle } from "@/components/translation/Translated";
import { Badge, Empty, ExternalLink, Panel, type Tone } from "@/components/ui/primitives";
import { Skeleton } from "@/components/ui/Skeleton";
import { type Schemas, api, unwrap } from "@/lib/api";
import { formatNumber, formatUtc } from "@/lib/format";
import { OWNERSHIP, category } from "@/lib/taxonomy";

type Report = Schemas["CoverageReport"];
type Gauge = Schemas["Gauge"];
const KIND: Record<string, { label: string; tone: Tone }> = {
  common: { label: "commun", tone: "green" },
  group_only: { label: "un seul groupe", tone: "amber" },
  partial: { label: "plusieurs groupes", tone: "cyan" },
};
const TH = "px-3 py-2 text-left font-medium text-muted";
const TD = "px-3 py-1.5 align-top";
const group = (key: string) => OWNERSHIP[key] ?? OWNERSHIP.unknown;
const share = (n: number | null) => (n === null ? "inconnue" : `${formatNumber(n * 100)} %`);

/** One hue: length carries the share, the tick carries the usual share of the group. */
function Gauges({ title, rows }: { title: string; rows: Gauge[] }) {
  return (
    <section>
      <h3 className="mb-2 text-xs font-medium text-muted">{title}</h3>
      <ul className="space-y-2.5">
        {rows.map((g) => (
          <li key={g.key} title={`Part ici ${share(g.share)}, part habituelle ${share(g.usual_share)}${g.p_value != null ? `, p = ${formatNumber(g.p_value, 3)}` : ""}`}>
            <p className="flex flex-wrap items-center justify-between gap-x-2 text-xs">
              <span>{g.label} {g.blind && <Badge tone="amber">angle mort</Badge>}</span>
              <span className="font-mono text-muted">{g.documents} doc. · {share(g.share)}</span>
            </p>
            <div className="relative mt-1 h-1.5 rounded bg-raised">
              <div className="h-full rounded bg-cyan" style={{ width: `${g.share * 100}%` }} />
              {g.usual_share != null && <span className="absolute -top-0.5 h-2.5 w-0.5 bg-fg" style={{ left: `${Math.min(g.usual_share * 100, 99.5)}%` }} aria-hidden />}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function SideBySide({ data }: { data: Report }) {
  const [picked, setPicked] = useState<string[]>([]);
  // First the most different groups, then whatever remains.
  const seen = new Set<string>();
  const first = data.articles.filter((a) => !seen.has(a.group) && seen.add(a.group));
  const ordered = [...first, ...data.articles.filter((a) => !first.includes(a))];
  const chosen = [0, 1, 2].map((i) => data.articles.find((a) => a.document_id === picked[i]) ?? ordered[i]).filter(Boolean);
  return (
    <Panel title={chosen.length > 1 ? "Articles côte à côte" : "Article collecté"}>
      <div className={`grid gap-px bg-line ${chosen.length >= 3 ? "lg:grid-cols-3" : chosen.length === 2 ? "lg:grid-cols-2" : ""}`} data-testid="side-by-side">
        {chosen.map((article, i) => (
          <article key={`${i}-${article.document_id}`} className="min-w-0 space-y-2 bg-surface-solid p-3 text-sm">
            <select
              aria-label={`Article ${i + 1}`}
              value={article.document_id}
              onChange={(e) => setPicked([0, 1, 2].map((n) => (n === i ? e.target.value : (chosen[n]?.document_id ?? ""))))}
              className="w-full rounded border border-line bg-raised px-2 py-1 text-xs"
            >
              {data.articles.map((a) => <option key={a.document_id} value={a.document_id}>{a.source_name} : {a.title.slice(0, 60)}</option>)}
            </select>
            <h3 dir="auto" className="font-medium"><ExternalLink href={article.url}><Translated text={article.title} language={article.language} mark /></ExternalLink></h3>
            <p className="text-[11px] text-muted">{article.source_name} · {group(article.group).label} · {languageName(article.language)} · {formatUtc(article.published_at)}</p>
            <FullText documentId={article.document_id} language={article.language} />
            <p dir="auto" className="text-xs text-muted">{article.excerpt}</p>
            {article.headline_note && <p className="text-xs"><span className="text-muted">Titre : </span>{article.headline_note}</p>}
            <p className="text-xs"><span className="text-muted">Rapporte : </span>{(article.facts ?? []).map((n) => `F${n}`).join(", ") || "aucune affirmation extraite"}</p>
            <p className="text-xs"><span className="text-muted">Ne mentionne pas : </span>{(article.omits ?? []).map((n) => `F${n}`).join(", ") || "rien de ce que les autres groupes partagent"}</p>
          </article>
        ))}
      </div>
    </Panel>
  );
}

function EventCoverage({ id }: { id: string }) {
  const [source, setSource] = useState<string | null>(null);
  const report = useQuery({
    queryKey: ["coverage", id],
    queryFn: () => unwrap(api.GET("/coverage/{event_id}", { params: { path: { event_id: id } } })),
    staleTime: 300_000,
  });
  if (report.isLoading) return <Panel><Skeleton lines={9} label="Comparaison des articles" /></Panel>;
  const data = report.data;
  if (!data) return <Panel><Empty>Comparaison indisponible pour cet événement.</Empty></Panel>;
  const groups = [...new Set(data.vocabulary.map((v) => `${v.group}|${v.language}`))];
  return (
    <div className="space-y-3">
      <header>
        <h2 className="text-lg" dir="auto"><Translated text={data.title} /></h2>
        <TranslationToggle />
        <p className="text-xs text-muted">{data.documents} documents, {data.sources.length} sources · <Link href={`/events?event=${id}`} className="text-cyan hover:underline">fiche de l&apos;événement</Link></p>
      </header>
      <Panel title="Qui en parle">
        <div className="grid gap-5 p-3 md:grid-cols-3">
          <Gauges title="Contrôle de la source" rows={data.ownership} />
          <Gauges title="Pays de la source" rows={data.countries} />
          <Gauges title="Langue" rows={data.languages} />
        </div>
        <p className="px-3 pb-3 text-[11px] text-muted">
          Trait vertical : part habituelle du groupe dans le corpus ({formatNumber(data.baseline_documents)} documents).
          {!data.testable && " Trop peu de documents pour annoncer un angle mort."}
        </p>
      </Panel>
      {data.articles.length > 0 && <SideBySide data={data} />}
      <Panel title="Affirmations alignées">
        {data.facts.length === 0 && <Empty>Aucune affirmation extraite de ces articles.</Empty>}
        <ul className="divide-y divide-line/60">
          {data.facts.map((f) => (
            <li key={f.id} className="flex gap-2 px-3 py-2 text-sm">
              <span className="w-8 shrink-0 font-mono text-xs text-muted">F{f.id}</span>
              <span className="min-w-0">
                <Translated text={f.text} />
                <span className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted">
                  <Badge tone={KIND[f.kind]?.tone}>{KIND[f.kind]?.label ?? f.kind}</Badge>{f.sources.join(", ")}
                </span>
              </span>
            </li>
          ))}
        </ul>
        {data.conflicts.length > 0 && (
          <div className="space-y-2 border-t border-line p-3 text-sm">
            <h3 className="text-xs font-medium text-red">Contradictions</h3>
            {data.conflicts.map((c, i) => (
              <div key={i} className="grid gap-2 rounded border border-red/40 p-2 md:grid-cols-2">
                {c.reason && <p className="text-[11px] text-red md:col-span-2">{c.reason}</p>}
                <p dir="auto"><Translated text={c.left_text} /><span className="block text-[11px] text-muted">{c.left_source}</span></p>
                <p dir="auto"><Translated text={c.right_text} /><span className="block text-[11px] text-muted">{c.right_source}</span></p>
              </div>
            ))}
          </div>
        )}
      </Panel>
      <div className="grid gap-3 lg:grid-cols-2">
        <Panel title="Acteurs et ton">
          {data.actors.length === 0 ? <Empty>Aucun acteur identifié.</Empty> : (
            <table className="w-full text-xs">
              <thead><tr className="border-b border-line"><th className={TH}>Acteur</th><th className={TH}>Groupe</th><th className={TH}>Mentions</th><th className={TH}>Ton, −1 à 1</th></tr></thead>
              <tbody>
                {data.actors.map((a) => (
                  <tr key={`${a.entity_id}-${a.group}`} className="border-b border-line/60">
                    <td className={TD} dir="auto">{a.name}</td><td className={TD}>{group(a.group).label}</td><td className={`${TD} font-mono`}>{a.mentions}</td>
                    <td className={`${TD} font-mono`}>{a.tone === null ? "non mesuré" : `${formatNumber(a.tone, 2)} (${a.measured} phrases)`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>
        <Panel title="Vocabulaire distinctif">
          {groups.length === 0 && <Empty>Trop peu de texte pour distinguer un vocabulaire.</Empty>}
          <div className="space-y-3 p-3">
            {groups.map((key) => {
              const [g, language] = key.split("|");
              return (
                <section key={key}>
                  <h3 className="mb-1 text-xs text-muted">{group(g).label} · {language}</h3>
                  <p className="flex flex-wrap gap-1" dir="auto">
                    {data.vocabulary.filter((v) => v.group === g && v.language === language).map((v) => <Badge key={v.word} title={`z = ${formatNumber(v.z, 1)}, ${v.count} occurrence(s)`}>{v.word}</Badge>)}
                  </p>
                </section>
              );
            })}
          </div>
        </Panel>
      </div>
      <EventFraming id={id} />
      <Narratives eventId={id} hideEmpty />
      <Panel title="Fiches des sources">
        <ul className="divide-y divide-line/60">
          {data.sources.map((s) => (
            <li key={s.id}>
              <button type="button" aria-expanded={source === s.id} onClick={() => setSource(source === s.id ? null : s.id)} className="flex w-full flex-wrap items-center gap-2 px-3 py-2 text-left text-sm hover:bg-raised">
                {s.name}<Badge>{s.group_label}</Badge>
                <span className="text-[11px] text-muted">{s.country ?? "pays non renseigné"} · {s.language ?? "langue inconnue"} · {s.documents} doc.</span>
              </button>
              {source === s.id && <SheetEditor id={s.id} />}
            </li>
          ))}
        </ul>
      </Panel>
      {data.limits.length > 0 && (
        <Panel title="Limites"><ul className="list-disc space-y-1 py-3 pr-3 pl-7 text-xs text-muted">{data.limits.map((l) => <li key={l}>{l}</li>)}</ul></Panel>
      )}
    </div>
  );
}

function CoverageView() {
  const selected = useSearchParams().get("event");
  const [language, setLanguage] = useState("");
  const overview = useQuery({ queryKey: ["coverage-overview"], queryFn: () => unwrap(api.GET("/coverage")) });
  const data = overview.data;
  return (
    <div className="grid h-full min-h-0 gap-3 overflow-y-auto p-3 lg:grid-cols-[300px_minmax(0,1fr)] lg:overflow-hidden">
      <div className="min-h-0 space-y-3 lg:overflow-y-auto">
        <p className="rounded border border-amber/40 bg-amber/5 px-3 py-2 text-xs" role="note" data-testid="coverage-note">
          {data?.note ?? "Ces mesures décrivent la couverture d'un événement, pas l'orientation d'un média."}
        </p>
        <Panel title="Événements les plus couverts" actions={
          <select aria-label="Langue d'origine" value={language} onChange={(e) => setLanguage(e.target.value)} className="rounded border border-line bg-raised px-1 py-0.5 text-[11px]">
            <option value="">toutes les langues</option>
            {[...new Set(data?.events.flatMap((e) => e.languages) ?? [])].sort().map((code) => <option key={code} value={code}>{languageName(code)}</option>)}
          </select>
        }>
          {overview.isLoading && <Skeleton lines={6} />}
          {data?.events.length === 0 && <Empty>Aucun événement couvert par plusieurs sources.</Empty>}
          <ul className="p-1.5">
            {data?.events.filter((e) => !language || e.languages.includes(language)).map((e) => (
              <li key={e.id}>
                <Link href={`/coverage?event=${e.id}`} aria-current={selected === e.id ? "page" : undefined} className={`block rounded px-2 py-1.5 text-xs hover:bg-raised ${selected === e.id ? "bg-raised text-cyan" : ""}`}>
                  <span className="line-clamp-2" dir="auto"><Translated text={e.title} /></span>
                  <span className="text-[11px] text-muted">{category(e.category).label} · {e.sources} sources, {e.documents} docs · {e.languages.join(", ")}</span>
                </Link>
              </li>
            ))}
          </ul>
        </Panel>
      </div>
      <div className="min-h-0 space-y-3 lg:overflow-y-auto">
        {!selected && <><MediaMapPanel /><GroupComparisons /><Narratives /></>}
        {selected ? <EventCoverage key={selected} id={selected} /> : (
          <Panel title="Sources par groupe, 30 jours">
            {overview.isLoading && <Skeleton lines={5} />}
            <table className="w-full text-sm">
              <thead><tr className="border-b border-line text-xs"><th className={TH}>Contrôle</th><th className={TH}>Sources</th><th className={TH}>Documents</th><th className={TH}>Langues</th></tr></thead>
              <tbody>
                {data?.groups.map((g) => (
                  <tr key={g.group} className="border-b border-line/60"><td className={TD}>{g.label}</td><td className={`${TD} font-mono`}>{g.sources}</td><td className={`${TD} font-mono`}>{formatNumber(g.documents_30d)}</td><td className={`${TD} text-xs text-muted`}>{g.languages.join(", ")}</td></tr>
                ))}
              </tbody>
            </table>
            <p className="p-3 text-xs text-muted">Choisissez un événement pour comparer les articles. Un groupe « non renseigné » attend un fait sourcé dans la fiche de la source.</p>
          </Panel>
        )}
      </div>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <CoverageView />
    </Suspense>
  );
}
