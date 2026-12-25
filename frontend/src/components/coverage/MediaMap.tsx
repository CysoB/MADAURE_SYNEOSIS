"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Badge, Empty, Panel } from "@/components/ui/primitives";
import { api, type Schemas, unwrap } from "@/lib/api";
import { formatNumber, formatUtc } from "@/lib/format";
import { category } from "@/lib/taxonomy";

type Profile = Schemas["SourceProfile"];
const TH = "px-2 py-1.5 text-left font-medium text-muted";
const TD = "px-2 py-1.5 align-top";
const total = (counts: Record<string, number>) => Object.values(counts).reduce((a, b) => a + b, 0);
const percent = (n: number, of: number) => (of ? `${Math.round((100 * n) / of)} %` : "—");

/** Shares as text over a one-hue bar: the number is always readable. */
function Shares({ counts, label, top = 4 }: { counts: Record<string, number>; label: (key: string) => string; top?: number }) {
  const sum = total(counts);
  const rows = Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, top);
  return (
    <ul className="space-y-1">
      {rows.map(([key, n]) => (
        <li key={key} className="text-[11px]">
          <span className="flex justify-between gap-2"><span>{label(key)}</span><span className="font-mono text-muted">{percent(n, sum)}</span></span>
          <span className="mt-0.5 block h-1 rounded bg-raised"><span className="block h-full rounded bg-cyan" style={{ width: `${(100 * n) / Math.max(1, sum)}%` }} /></span>
        </li>
      ))}
    </ul>
  );
}

function Scatter({ rows, picked, onPick }: { rows: Profile[]; picked: string | null; onPick: (id: string) => void }) {
  const reach = (axis: "x" | "y") => Math.max(0.001, ...rows.map((r) => Math.abs(r[axis] ?? 0)));
  const [rx, ry] = [reach("x"), reach("y")];
  const [hover, setHover] = useState<string | null>(null);
  const shown = rows.find((r) => r.id === (hover ?? picked));
  return (
    <div className="relative">
      <svg viewBox="0 0 640 360" className="w-full" role="img" aria-label={`Position de ${rows.length} sources ; le tableau dessous donne les mêmes valeurs.`}>
        <line x1="0" x2="640" y1="180" y2="180" className="stroke-line" /><line x1="320" x2="320" y1="0" y2="360" className="stroke-line" />
        {rows.map((r) => {
          const [cx, cy] = [320 + ((r.x ?? 0) / rx) * 300, 180 - ((r.y ?? 0) / ry) * 165];
          const active = r.id === hover || r.id === picked;
          return (
            <g key={r.id} role="button" tabIndex={0} aria-label={r.name} className="cursor-pointer outline-none"
              onMouseEnter={() => setHover(r.id)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(r.id)} onBlur={() => setHover(null)}
              onClick={() => onPick(r.id)} onKeyDown={(e) => e.key === "Enter" && onPick(r.id)}>
              <circle cx={cx} cy={cy} r="12" fill="transparent" />
              <circle cx={cx} cy={cy} r={active ? 7 : 5} strokeWidth="2" className={`stroke-surface-solid ${active ? "fill-cyan" : "fill-muted"}`} />
            </g>
          );
        })}
      </svg>
      <p className="min-h-5 px-3 text-xs" aria-live="polite">
        {shown ? `${shown.name} · ${shown.country ?? "pays non renseigné"} · ${shown.documents} documents` : "Survolez ou choisissez un point pour lire la source."}
      </p>
    </div>
  );
}

export function MediaMapPanel() {
  const [picked, setPicked] = useState<string | null>(null);
  const map = useQuery({ queryKey: ["media-map"], queryFn: () => unwrap(api.GET("/media/map")), staleTime: 600_000 });
  const data = map.data;
  if (map.isError) return <Panel title="Carte des médias"><Empty>Carte indisponible : l’API ne répond pas.</Empty></Panel>;
  if (!data) return null;
  const placed = data.sources.filter((s) => s.x !== null);
  const chosen = data.sources.find((s) => s.id === picked);
  const frame = (key: string) => data.frames[key] ?? key;
  return (
    <Panel title="Carte des médias, 30 jours">
      <p className="mx-3 mt-3 rounded border border-amber/40 bg-amber/5 px-3 py-2 text-xs" role="note" data-testid="media-map-note">{data.note}</p>
      {!data.computed_at && <Empty>Carte pas encore calculée. Elle se calcule en arrière-plan toutes les six heures.</Empty>}
      {data.computed_at && !data.explained && (
        <Empty>Il faut {data.minimum_sources} sources d’au moins {data.minimum_documents} documents ; il y en a moins pour l’instant.</Empty>
      )}
      {data.explained && (
        <div className="grid gap-3 p-3 xl:grid-cols-[minmax(0,1fr)_260px]">
          <div>
            <Scatter rows={placed} picked={picked} onPick={setPicked} />
            <p className="px-3 text-[11px] text-muted">
              {placed.length} sources placées selon leurs sujets et leurs angles. Deux points proches couvrent l’actualité de façon semblable.
              Les axes n’ont pas de nom : ils résument {Math.round(100 * (data.explained[0] + data.explained[1]))} % des différences. Calcul du {formatUtc(data.computed_at)}.
            </p>
          </div>
          <div className="space-y-3 text-xs">
            {!chosen && <p className="text-muted">Choisissez une source pour voir ses sujets, ses angles et le ton par acteur.</p>}
            {chosen && (
              <>
                <h3 className="text-sm font-medium" dir="auto">{chosen.name}</h3>
                <div><h4 className="mb-1 text-muted">Sujets choisis</h4><Shares counts={chosen.categories} label={(k) => category(k).label} /></div>
                <div><h4 className="mb-1 text-muted">Angles</h4><Shares counts={chosen.frames} label={frame} /></div>
                <div>
                  <h4 className="mb-1 text-muted">Ton par acteur, −1 à 1</h4>
                  {Object.keys(chosen.tones).length === 0 && <p>Non mesuré : trop peu de titres lisibles par le lexique.</p>}
                  {Object.entries(chosen.tones).map(([name, t]) => <p key={name} className="flex justify-between gap-2"><span dir="auto">{name}</span><span className="font-mono">{formatNumber(t.tone, 2)} <span className="text-muted">({t.documents})</span></span></p>)}
                </div>
              </>
            )}
          </div>
        </div>
      )}
      {data.sources.length > 0 && (
        <details className="border-t border-line p-3 text-xs">
          <summary className="cursor-pointer text-muted">Tableau des {data.sources.length} sources</summary>
          <div className="mt-2 max-h-80 overflow-auto">
            <table className="w-full">
              <thead><tr><th className={TH}>Source</th><th className={TH}>Pays</th><th className={TH}>Documents</th><th className={TH}>Premier sujet</th><th className={TH}>Premier angle</th></tr></thead>
              <tbody>
                {data.sources.map((s) => {
                  const first = (c: Record<string, number>) => Object.entries(c).sort((a, b) => b[1] - a[1])[0];
                  const [subject, angle] = [first(s.categories), first(s.frames)];
                  return (
                    <tr key={s.id} className="border-t border-line/60">
                      <td className={TD}><button className="text-left text-cyan hover:underline" onClick={() => setPicked(s.id)}>{s.name}</button></td>
                      <td className={TD}>{s.country ?? "—"}</td><td className={`${TD} font-mono`}>{s.documents}</td>
                      <td className={TD}>{subject ? `${category(subject[0]).label} ${percent(subject[1], s.documents)}` : "—"}</td>
                      <td className={TD}>{angle ? `${frame(angle[0])} ${percent(angle[1], s.documents)}` : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </Panel>
  );
}

/** Groups of the registry side by side: same measures, no judgement. */
export function GroupComparisons() {
  const [key, setKey] = useState("chinese");
  const map = useQuery({ queryKey: ["media-map"], queryFn: () => unwrap(api.GET("/media/map")), staleTime: 600_000 });
  const data = map.data;
  const chosen = data?.comparisons.find((c) => c.key === key);
  if (!data || !chosen) return null;
  return (
    <Panel title="Regards croisés, 30 jours" actions={
      <select aria-label="Comparaison" value={key} onChange={(e) => setKey(e.target.value)} className="rounded border border-line bg-raised px-1 py-0.5 text-xs">
        {data.comparisons.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
      </select>
    }>
      <div className="grid gap-px bg-line md:grid-cols-3" data-testid="group-comparison">
        {chosen.groups.map((g) => (
          <section key={g.name} className="space-y-3 bg-surface-solid p-3 text-xs">
            <h3 className="text-sm font-medium">{g.name}</h3>
            <p className="text-muted">{g.documents} documents · {g.sources.join(", ") || "aucune source lue"}</p>
            {g.documents < data.minimum_documents ? <Badge tone="amber">trop peu de documents pour comparer</Badge> : (
              <><div><h4 className="mb-1 text-muted">Sujets</h4><Shares counts={g.categories} label={(k) => category(k).label} top={5} /></div>
                <div><h4 className="mb-1 text-muted">Angles</h4><Shares counts={g.frames} label={(k) => data.frames[k] ?? k} /></div></>
            )}
          </section>
        ))}
      </div>
      <p className="p-3 text-[11px] text-muted">Groupes tirés du registre des sources (pays, contrôle de l’éditeur), jamais d’un modèle.</p>
    </Panel>
  );
}

export function EventFraming({ id }: { id: string }) {
  const framing = useQuery({ queryKey: ["framing", id], queryFn: () => unwrap(api.GET("/media/framing/{event_id}", { params: { path: { event_id: id } } })) });
  const data = framing.data;
  if (!data?.days.length) return null;
  const keys = Object.keys(data.frames).filter((k) => data.days.some((d) => d.frames[k]));
  return (
    <Panel title="Angle des affirmations, jour par jour">
      <div className="overflow-x-auto p-3">
        <table className="w-full text-xs" data-testid="event-framing">
          <thead><tr><th className={TH}>Jour</th><th className={TH}>Affirmations</th>{keys.map((k) => <th key={k} className={TH}>{data.frames[k]}</th>)}</tr></thead>
          <tbody>
            {data.days.map((d) => (
              <tr key={d.day} className="border-t border-line/60">
                <td className={`${TD} font-mono`}>{d.day}</td>
                <td className={`${TD} font-mono`}>{d.statements}, {d.sources} source(s)</td>
                {keys.map((k) => {
                  const n = d.frames[k] ?? 0;
                  return <td key={k} className={TD}><span className="block rounded px-1 font-mono" style={{ backgroundColor: `color-mix(in srgb, var(--color-cyan) ${Math.round((40 * n) / d.statements)}%, transparent)` }}>{n ? percent(n, d.statements) : "0"}</span></td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-[11px] text-muted">Angle le plus proche de chaque affirmation, mesuré par le modèle de sens local. Un jour de deux affirmations ne dit rien d’une tendance.</p>
      </div>
    </Panel>
  );
}
