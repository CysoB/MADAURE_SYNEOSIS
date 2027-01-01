"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { ChartPanel } from "@/components/charts/Chart";
import { timeOption } from "@/components/charts/options";
import { FlowPanel } from "@/components/health/FlowPanel";
import { FreshnessPanel, RoutesPanel } from "@/components/health/FreshnessPanels";
import { KpiTile } from "@/components/ui/kpi";
import { Badge, Button, Empty, Panel, type Tone } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";
import { formatNumber, formatUtc } from "@/lib/format";

type Quota = { left: number | null; limit: number | null; paused: boolean };
type State = {
  at: string;
  problems: string[];
  services: Record<string, string>;
  connectors: { states?: Record<string, number>; failing?: { id: string; failures: number; error: string }[] };
  queues: { llm?: Record<string, number>; index?: number; heavy?: string | null };
  quota: Record<string, Quota>;
  memory: { programs?: Record<string, number>; containers?: Record<string, number>; total_mb?: number; reserved_mb?: number; budget_mb?: number; available_mb?: number };
  disk: { free_gb?: number; folders_mb?: Record<string, number> };
  backups: { count?: number; last?: string | null; last_at?: string | null; last_mb?: number | null; restore_test?: { ok: boolean; at: string; tables: number; rows: number } | null };
};
type Availability = { programs: Record<string, { share: number; hours: number } | null>; restarts: { at: string; name: string; cause: string }[] };
type Sample = { at: string } & Record<string, number | null>;

const CURVES = [
  { key: "memory_mb", title: "Mémoire de Synoesis (Mo)", unit: "Mo" },
  { key: "reserved_mb", title: "Mémoire réservée (Mo)", unit: "Mo" },
  { key: "backlog", title: "Articles en file d’analyse", unit: "articles" },
  { key: "search_ms", title: "Durée d’une recherche (ms)", unit: "ms" },
  { key: "llm_queue", title: "Tâches en attente d’un modèle", unit: "tâches" },
  { key: "failed_runs", title: "Collectes en échec par relevé", unit: "collectes" },
];
const PROGRAMS: Record<string, string> = { worker: "worker", models: "modèles", api: "api", front: "interface", mcp: "mcp" };
const SOURCE_STATES: Record<string, string> = { probation: "en probation", active: "actives", degraded: "dégradées", retired: "retirées", paused: "en pause" };
const TASKS: Record<string, string> = { translate: "traductions", retitle: "titres à relire", claims: "extractions", classify: "classements", label: "étiquettes", narrative: "récits", "brief.watchlist": "briefs" };

function Rows({ rows }: { rows: [string, React.ReactNode, Tone?][] }) {
  return (
    <ul className="divide-y divide-line/60 text-xs">
      {rows.map(([name, value, tone]) => (
        <li key={name} className="flex items-center gap-2 px-3 py-1.5">
          <span>{name}</span>
          <span className="ml-auto font-mono">{tone ? <Badge tone={tone}>{value}</Badge> : value}</span>
        </li>
      ))}
    </ul>
  );
}

function Curve({ samples, curve }: { samples: Sample[]; curve: (typeof CURVES)[number] }) {
  const { option, table } = useMemo(() => {
    const points = samples.map((s) => ({ at: s.at, value: s[curve.key] ?? null }));
    return { option: timeOption(points, curve.unit), table: { columns: ["Heure (UTC)", curve.title], rows: points.map((p) => [formatUtc(p.at), p.value]) } };
  }, [samples, curve]);
  return <ChartPanel title={curve.title} option={option} table={table} height={180} />;
}

export default function Page() {
  const [hours, setHours] = useState(24);
  const state = useQuery({ queryKey: ["system-state"], queryFn: () => unwrap(api.GET("/health/state")) as Promise<unknown> as Promise<State>, refetchInterval: 30_000 });
  const journal = useQuery({
    queryKey: ["system-journal", hours],
    queryFn: () => unwrap(api.GET("/health/journal", { params: { query: { hours } } })) as Promise<unknown> as Promise<Sample[]>,
    refetchInterval: 300_000,
  });
  const uptime = useQuery({
    queryKey: ["system-availability", hours],
    queryFn: () => unwrap(api.GET("/health/availability", { params: { query: { hours } } })) as Promise<unknown> as Promise<Availability>,
    refetchInterval: 60_000,
  });
  const s = state.data;
  if (state.isError) return <Empty>État indisponible : l’API ne répond pas. Lancer « python -m synoesis.ops up ».</Empty>;
  const samples = journal.data ?? [];
  const waiting = Object.values(s?.queues.llm ?? {}).reduce((a, b) => a + b, 0);
  const restore = s?.backups.restore_test;
  return (
    <div className="h-full space-y-3 overflow-y-auto p-3" data-testid="health">
      <Panel title="À surveiller">
        {!s && <p className="p-3 text-xs text-muted">Relevé en cours…</p>}
        {s?.problems.length === 0 && <p className="p-3 text-xs"><Badge tone="green">rien à signaler</Badge></p>}
        {!!s?.problems.length && <ul className="space-y-1 p-3 text-xs">{s.problems.map((p) => <li key={p}><Badge tone="amber">à voir</Badge> {p}</li>)}</ul>}
      </Panel>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <KpiTile label="Mémoire de Synoesis" value={s?.memory.total_mb ?? null} unit="Mo" definition={`Programmes et conteneurs du projet. Accordée : ${formatNumber(s?.memory.budget_mb)} Mo. Réservée auprès de Windows : ${formatNumber(s?.memory.reserved_mb)} Mo, dont une partie ne sert pas.`} />
        <KpiTile label="Disque libre" value={s?.disk.free_gb ?? null} unit="Go" definition="Place libre sur le disque du projet. Alerte sous 10 Go." />
        <KpiTile label="Tâches en attente" value={s ? waiting : null} unit="tâches" definition="Tâches de fond qui attendent un modèle ou leur tour." />
        <KpiTile label="Sauvegardes gardées" value={s?.backups.count ?? null} unit="fichiers" definition="Sauvegardes de la base dans var/backups." />
      </div>
      <FlowPanel />
      <div className="grid gap-3 lg:grid-cols-3">
        <Panel title="Services">
          <Rows rows={Object.entries(s?.services ?? {}).map(([n, v]) => [n, v === "ok" ? "en marche" : v === "arrêté à la demande" ? v : "arrêté", v === "ok" ? "green" : v === "arrêté à la demande" ? "muted" : "red"])} />
        </Panel>
        <Panel title="Mémoire (Mo)">
          <Rows rows={[...Object.entries(s?.memory.programs ?? {}), ...Object.entries(s?.memory.containers ?? {})].sort((a, b) => b[1] - a[1]).map(([n, v]) => [n, formatNumber(v)])} />
        </Panel>
        <Panel title="Files d’attente">
          <Rows rows={[...Object.entries(s?.queues.llm ?? {}).map(([n, v]): [string, string] => [TASKS[n] ?? n, formatNumber(v)]), ["messages d’index", formatNumber(s?.queues.index ?? null)], ["tâche lourde en cours", s?.queues.heavy ?? "aucune"]]} />
        </Panel>
        <Panel title="Quota par modèle, requêtes du jour">
          <Rows rows={Object.entries(s?.quota ?? {}).map(([n, q]) => [n, q.limit == null ? "inconnu" : `${formatNumber(q.left)} sur ${formatNumber(q.limit)}`, q.paused ? "amber" : undefined])} />
        </Panel>
        <Panel title="Connecteurs">
          <Rows rows={Object.entries(s?.connectors.states ?? {}).map(([n, v]) => [SOURCE_STATES[n] ?? n, formatNumber(v)])} />
          <ul className="px-3 pb-2 text-[11px] text-amber">{s?.connectors.failing?.map((f) => <li key={f.id} title={f.error}>{f.id} : {f.failures} échecs de suite</li>)}</ul>
        </Panel>
        <Panel title={`Disponibilité, ${hours < 48 ? `${hours} h` : `${hours / 24} j`}`}>
          <Rows rows={Object.entries(uptime.data?.programs ?? {}).map(([n, p]): [string, string, Tone?] => [PROGRAMS[n] ?? n, p ? `${formatNumber(Math.round(p.share * 1000) / 10)} % sur ${formatNumber(p.hours)} h` : "pas encore mesurée", p ? (p.share > 0.99 ? "green" : "amber") : undefined])} />
          <ul className="space-y-0.5 px-3 pb-2 text-[11px] text-muted" data-testid="restarts">
            {uptime.data?.restarts.length === 0 && <li>aucune relance automatique</li>}
            {uptime.data?.restarts.slice(-6).reverse().map((r) => <li key={r.at + r.name}>{formatUtc(r.at)} · {PROGRAMS[r.name] ?? r.name} : {r.cause}</li>)}
          </ul>
        </Panel>
        <Panel title="Sauvegardes et disque">
          <Rows rows={[
            ["dernière sauvegarde", s?.backups.last_at ? formatUtc(s.backups.last_at) : "aucune"],
            ["taille", s?.backups.last_mb == null ? "—" : `${formatNumber(s.backups.last_mb)} Mo`],
            ["restauration testée", restore ? `${formatUtc(restore.at)}, ${formatNumber(restore.rows)} lignes` : "jamais", restore ? (restore.ok ? "green" : "red") : "amber"],
            ...Object.entries(s?.disk.folders_mb ?? {}).map(([n, v]): [string, string] => [`dossier ${n}`, `${formatNumber(v)} Mo`]),
          ]} />
        </Panel>
      </div>
      <FreshnessPanel hours={hours} />
      <RoutesPanel />
      <div className="flex items-center gap-1 text-xs">
        <span className="text-muted">Période :</span>
        {[6, 24, 72, 168].map((h) => <Button key={h} tone={h === hours ? "primary" : "ghost"} aria-pressed={h === hours} onClick={() => setHours(h)}>{h < 48 ? `${h} h` : `${h / 24} j`}</Button>)}
      </div>
      {journal.isSuccess && !samples.length ? <Empty>Aucun relevé sur la période. Le gardien en écrit un toutes les cinq minutes.</Empty> : (
        <div className="grid gap-3 lg:grid-cols-2">{CURVES.map((c) => <Curve key={c.key} samples={samples} curve={c} />)}</div>
      )}
    </div>
  );
}
