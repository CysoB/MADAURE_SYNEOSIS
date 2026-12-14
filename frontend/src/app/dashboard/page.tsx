"use client";

import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useState } from "react";

import { Badge, Empty, Panel } from "@/components/ui/primitives";
import { API_BASE } from "@/lib/api";
import { category } from "@/lib/taxonomy";

const OpsMap = dynamic(() => import("@/components/map/OpsMap").then((m) => m.OpsMap), { ssr: false });

type Dash = {
  note: string;
  missing: string[];
  kpis: Record<string, number>;
  sources?: { id: string; name: string }[];
  categories: [string, number][];
  timeline: [string, number][];
  countries: { country: string; events: number; lat: number | null; lon: number | null; categories: [string, number][] }[];
  people: { id: string; name: string; mentions: number; documents: number; titles: { id: string; title: string }[] }[];
  organizations: { id: string; name: string; mentions: number; documents: number }[];
  priority: Record<string, { id: string; title: string; severity: string; confirmation: string; country: string | null }[]>;
  alerts: { id: string; title: string; severity: string; event_id?: string }[];
};

const KPI_LABELS: Record<string, string> = {
  documents: "Documents",
  events: "Événements",
  alerts_open: "Alertes nouvelles",
  alerts_high: "Alertes élevées",
  countries: "Pays",
  entities: "Entités",
  sources_active: "Sources actives",
  correlations: "Corrélations",
  scenarios: "Prospectives",
};

export default function Page() {
  const [days, setDays] = useState(30);
  const [country, setCountry] = useState("");
  const [pickedCategory, setPickedCategory] = useState("");
  const [severity, setSeverity] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [picked, setPicked] = useState("");
  const data = useQuery({
    queryKey: ["dashboard", days, country, pickedCategory, severity, sourceId],
    queryFn: async () => {
      const query = new URLSearchParams({ days: String(days) });
      if (country) query.set("country", country);
      if (pickedCategory) query.set("category", pickedCategory);
      if (severity) query.set("severity", severity);
      if (sourceId) query.set("source_id", sourceId);
      const response = await fetch(`${API_BASE}/dashboard?${query}`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<Dash>;
    },
  });
  const dash = data.data;
  const features = (dash?.countries ?? [])
    .filter((row) => row.lat !== null && row.lon !== null)
    .map((row) => ({
      geometry: { coordinates: [row.lon as number, row.lat as number] },
      properties: { id: row.country, title: `${row.country} · ${row.events}`, category: "other", confirmation_level: "corroborated" },
    }));
  const max = Math.max(1, ...(dash?.timeline ?? []).map((row) => row[1]));
  return (
    <div className="h-full space-y-3 overflow-y-auto p-3">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <label>
          Période
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} className="ml-2 rounded border border-line bg-raised px-2 py-1">
            <option value={7}>7 jours</option>
            <option value={30}>30 jours</option>
            <option value={90}>90 jours</option>
          </select>
        </label>
        <input value={country} onChange={(e) => setCountry(e.target.value.toUpperCase())} placeholder="Pays ISO2" className="w-24 rounded border border-line bg-raised px-2 py-1" />
        <select value={pickedCategory} onChange={(e) => setPickedCategory(e.target.value)} className="rounded border border-line bg-raised px-2 py-1" aria-label="Catégorie">
          <option value="">Toutes les catégories</option>
          <option value="diplomacy">Diplomatie</option>
          <option value="defense">Défense</option>
          <option value="political_violence">Conflits</option>
          <option value="economy">Économie</option>
          <option value="energy">Énergie</option>
          <option value="domestic_politics">Politique</option>
          <option value="health">Santé</option>
          <option value="society">Société</option>
          <option value="technology">Technologie</option>
          <option value="natural_disaster">Environnement</option>
          <option value="sport">Sport</option>
        </select>
        <select value={severity} onChange={(e) => setSeverity(e.target.value)} className="rounded border border-line bg-raised px-2 py-1" aria-label="Gravité">
          <option value="">Toutes les gravités</option>
          <option value="critical">Critique</option>
          <option value="high">Élevée</option>
          <option value="moderate">Modérée</option>
          <option value="low">Faible</option>
          <option value="info">Information</option>
        </select>
        <select value={sourceId} onChange={(e) => setSourceId(e.target.value)} className="max-w-48 rounded border border-line bg-raised px-2 py-1" aria-label="Source">
          <option value="">Toutes les sources</option>
          {(dash?.sources ?? []).map((source) => (
            <option key={source.id} value={source.id}>{source.name}</option>
          ))}
        </select>
        <span className="text-faint">{dash?.note}</span>
        <Link href="/hypergraph" className="text-cyan">Hypergraphe</Link>
      </div>
      {data.isLoading && <Empty>Lecture du corpus…</Empty>}
      {dash?.missing?.map((item) => <p key={item} className="text-xs text-amber">{item}</p>)}
      <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
        {Object.entries(dash?.kpis ?? {}).map(([key, value]) => (
          <div key={key} className="rounded-lg border border-line p-2">
            <p className="text-[10px] text-faint uppercase">{KPI_LABELS[key] ?? key}</p>
            <p className="font-mono text-lg">{value}</p>
          </div>
        ))}
      </div>
      <div className="grid gap-3 xl:grid-cols-2">
        <Panel title="Carte des pays cités" className="relative h-[360px] min-h-0 overflow-hidden">
          <OpsMap
            features={features}
            toggles={{ heatmap: false, points: true, arcs: false, zones: false }}
            selected={picked}
            onPick={setPicked}
            interactive
          />
        </Panel>
        <Panel title="Alertes importantes" className="min-h-0">
          <ul className="space-y-2 p-3 text-xs">
            {(dash?.alerts ?? []).length === 0 && <Empty>Aucune alerte élevée dans les alertes ouvertes.</Empty>}
            {(dash?.alerts ?? []).map((alert) => (
              <li key={alert.id}>
                <Link className="text-cyan hover:underline" href={alert.event_id ? `/events?event=${alert.event_id}` : `/alerts?alert=${alert.id}`}>
                  {alert.severity} · {alert.title}
                </Link>
              </li>
            ))}
          </ul>
        </Panel>
      </div>
      <Panel title="Événements prioritaires par catégorie">
        <div className="grid gap-3 p-3 md:grid-cols-2 xl:grid-cols-3">
          {Object.entries(dash?.priority ?? {}).map(([key, rows]) => (
            <section key={key}>
              <h2 className="mb-1 text-[11px] text-muted">{category(key).label}</h2>
              {rows.map((row) => (
                <Link key={row.id} href={`/events?event=${row.id}`} className="mb-1 block text-xs hover:text-cyan">
                  <Badge>{row.severity}</Badge> {row.title}
                </Link>
              ))}
            </section>
          ))}
        </div>
      </Panel>
      <div className="grid gap-3 lg:grid-cols-2">
        <Panel title="Personnalités les plus citées">
          <ul className="space-y-2 p-3 text-xs">
            {(dash?.people ?? []).length === 0 && <Empty>Aucune personne dans les événements de la période.</Empty>}
            {(dash?.people ?? []).map((person) => (
              <li key={person.id}>
                <Link href={`/graph?entity=${person.id}`} className="text-cyan hover:underline">{person.name}</Link>
                <span className="text-faint"> · {person.mentions} événement(s) · {person.documents} fiche(s)</span>
              </li>
            ))}
          </ul>
        </Panel>
        <Panel title="Organisations et groupes">
          <ul className="space-y-2 p-3 text-xs">
            {(dash?.organizations ?? []).map((org) => (
              <li key={org.id}>
                <Link href={`/graph?entity=${org.id}`} className="text-cyan hover:underline">{org.name}</Link>
                <span className="text-faint"> · {org.mentions} événement(s)</span>
              </li>
            ))}
          </ul>
        </Panel>
      </div>
      <Panel title="Évolution du nombre d'événements">
        <div className="flex h-32 items-end gap-1 p-3">
          {(dash?.timeline ?? []).map(([day, count]) => (
            <div key={day} className="flex min-w-0 flex-1 flex-col items-center gap-1" title={`${day} · ${count}`}>
              <div className="w-full rounded-t bg-cyan/70" style={{ height: `${Math.max(4, (count / max) * 96)}px` }} />
              <span className="hidden font-mono text-[9px] text-faint md:block">{day.slice(5)}</span>
            </div>
          ))}
        </div>
      </Panel>
    </div>
  );
}
