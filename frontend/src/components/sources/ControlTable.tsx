"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { INPUT } from "@/components/flow/fields";
import { Badge, Button, Panel, type Tone } from "@/components/ui/primitives";
import { api, type Schemas, unwrap } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

type Row = Schemas["SourceControl"];
type Change = { ids: string[]; control?: Record<string, unknown>; status?: "paused" | "retired" | "resume" };
const STATUS: Record<string, [string, Tone]> = {
  active: ["active", "green"], probation: ["en probation", "cyan"], degraded: ["dégradée", "amber"], paused: ["en pause", "muted"],
  retired: ["retirée", "muted"], disabled_missing_credentials: ["clé absente", "amber"],
};
const every = (minutes: number) => (minutes < 120 ? `${minutes} min` : `${formatNumber(minutes / 60, 1)} h`);

function Filter({ label, value, options, onChange }: { label: string; value: string; options: string[]; onChange: (v: string) => void }) {
  return (
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)} className={INPUT}>
      <option value="">{label} : tous</option>
      {options.map((o) => <option key={o} value={o}>{STATUS[o]?.[0] ?? o}</option>)}
    </select>
  );
}

export function ControlTable() {
  const client = useQueryClient();
  const list = useQuery({ queryKey: ["source-controls"], queryFn: () => unwrap(api.GET("/flow/sources")) });
  const [filter, setFilter] = useState({ text: "", language: "", country: "", family: "", status: "" });
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const all = useMemo(() => list.data ?? [], [list.data]);
  const rows = useMemo(() => all.filter((r) =>
    (!filter.language || r.language === filter.language) && (!filter.country || r.country === filter.country)
    && (!filter.family || r.family === filter.family) && (!filter.status || r.status === filter.status)
    && `${r.name} ${r.id}`.toLowerCase().includes(filter.text.trim().toLowerCase())), [all, filter]);
  const values = (key: "language" | "country" | "family" | "status") => [...new Set(all.map((r) => r[key]).filter((v): v is string => !!v))].sort();
  const refresh = () => { for (const key of ["source-controls", "sources", "flow-estimate"]) void client.invalidateQueries({ queryKey: [key] }); };
  const change = useMutation({
    mutationFn: (c: Change) => unwrap(api.PATCH("/flow/sources", { body: c as never })),
    onSuccess: (done) => { refresh(); toast.success(`${done.length} source(s) modifiée(s)`); },
    onError: (e) => toast.error((e as Error).message),
  });
  const release = useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/flow/sources/{source_id}/release", { params: { path: { source_id: id } } })),
    onSuccess: (done) => { refresh(); toast.success(`${done.released} article(s) envoyés à l’analyse`); },
    onError: (e) => toast.error((e as Error).message),
  });
  const ids = rows.filter((r) => chosen.has(r.id)).map((r) => r.id);
  const group = (c: Omit<Change, "ids">) => change.mutate({ ids, ...c });
  const one = (r: Row, control: Record<string, unknown>) => change.mutate({ ids: [r.id], control });
  const toggle = (id: string) => setChosen((old) => { const next = new Set(old); if (!next.delete(id)) next.add(id); return next; });
  const allOn = rows.length > 0 && ids.length === rows.length;
  return (
    <Panel title={`Priorité et rythme · ${rows.length} sources`}>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">
        <input aria-label="Chercher une source" placeholder="Nom" value={filter.text} onChange={(e) => setFilter({ ...filter, text: e.target.value })} className={cn(INPUT, "w-36")} />
        <Filter label="Langue" value={filter.language} options={values("language")} onChange={(language) => setFilter({ ...filter, language })} />
        <Filter label="Pays" value={filter.country} options={values("country")} onChange={(country) => setFilter({ ...filter, country })} />
        <Filter label="Famille" value={filter.family} options={values("family")} onChange={(family) => setFilter({ ...filter, family })} />
        <Filter label="État" value={filter.status} options={values("status")} onChange={(status) => setFilter({ ...filter, status })} />
      </div>
      {ids.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-line bg-cyan/5 px-3 py-2 text-xs" role="toolbar" aria-label="Actions groupées">
          <span className="mr-1">{ids.length} choisie(s)</span>
          <Button disabled={change.isPending} onClick={() => group({ control: { priority: "haute" } })}>Priorité haute</Button>
          <Button disabled={change.isPending} onClick={() => group({ control: { priority: "normale" } })}>normale</Button>
          <Button disabled={change.isPending} onClick={() => group({ control: { priority: "basse" } })}>basse</Button>
          <span className="mx-1 h-4 w-px bg-line-strong" aria-hidden />
          <Button disabled={change.isPending} onClick={() => group({ control: { mode: "complet" } })}>Analyse complète</Button>
          <Button disabled={change.isPending} onClick={() => group({ control: { mode: "métadonnées" } })}>Métadonnées seulement</Button>
          <span className="mx-1 h-4 w-px bg-line-strong" aria-hidden />
          <Button disabled={change.isPending} onClick={() => group({ status: "paused" })}>Mettre en pause</Button>
          <Button disabled={change.isPending} onClick={() => group({ status: "resume" })}>Reprendre</Button>
          <Button disabled={change.isPending} className="text-red" onClick={() => window.confirm(`Retirer ${ids.length} source(s) ? Elles ne seront plus visitées. Leurs articles sont gardés.`) && group({ status: "retired" })}>Retirer</Button>
        </div>
      )}
      <div className="max-h-[560px] overflow-auto">
        <table className="w-full text-xs" data-testid="source-controls">
          <thead className="sticky top-0 z-10 bg-surface-solid text-left text-[11px] text-muted">
            <tr className="border-b border-line">
              <th className="w-8 px-3 py-2"><input type="checkbox" aria-label="Tout choisir" checked={allOn} onChange={() => setChosen(allOn ? new Set() : new Set(rows.map((r) => r.id)))} /></th>
              {["Source", "État", "Priorité", "Toutes les", "Plafond par visite", "Analyse", "Par jour", ""].map((h) => <th key={h} className="px-2 py-2 font-medium">{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} className={cn("border-b border-line/50 hover:bg-raised/60", r.status === "retired" && "opacity-60")}>
                <td className="px-3 py-1.5"><input type="checkbox" aria-label={`Choisir ${r.name}`} checked={chosen.has(r.id)} onChange={() => toggle(r.id)} /></td>
                <td className="px-2 py-1.5"><p>{r.name}</p><p className="font-mono text-[10px] text-muted">{[r.language, r.country, r.family].filter(Boolean).join(" · ")}</p></td>
                <td className="px-2 py-1.5"><Badge tone={STATUS[r.status]?.[1] ?? "muted"}>{STATUS[r.status]?.[0] ?? r.status}</Badge>{r.failure_kind && r.failures > 0 && <p className="mt-0.5 text-[11px] text-amber">{r.failure_kind}, {r.failures} fois</p>}</td>
                <td className="px-2 py-1.5">
                  <select aria-label={`Priorité de ${r.name}`} value={r.priority} onChange={(e) => one(r, { priority: e.target.value })} className={INPUT}>{["haute", "normale", "basse"].map((p) => <option key={p}>{p}</option>)}</select>
                </td>
                <td className="px-2 py-1.5">
                  <select aria-label={`Rythme de ${r.name}`} value={r.interval_min ?? ""} onChange={(e) => one(r, { interval_min: e.target.value ? Number(e.target.value) : null })} className={INPUT}>
                    <option value="">{r.minutes ? `auto, ${every(r.minutes)}` : "auto"}</option>
                    {[...new Set([10, 15, 30, 60, 180, 360, 720, 1440, ...(r.interval_min ? [r.interval_min] : [])])].sort((a, b) => a - b).map((m) => <option key={m} value={m}>{every(m)}</option>)}
                  </select>
                </td>
                <td className="px-2 py-1.5">
                  <input type="number" min={1} max={1000} aria-label={`Plafond de ${r.name}`} placeholder="fiche" defaultValue={r.max_per_run ?? ""} key={`${r.id}-${r.max_per_run}`}
                    onBlur={(e) => { const v = e.target.value ? Number(e.target.value) : null; if (v !== r.max_per_run) one(r, { max_per_run: v }); }} className={cn(INPUT, "w-20 text-right")} />
                  {r.left > 0 && <p className="text-[10px] text-muted">{r.left} laissés pour la visite suivante</p>}
                  {r.gap && <p className="text-[10px] text-amber">des articles ont pu passer entre deux visites</p>}
                </td>
                <td className="px-2 py-1.5">
                  <select aria-label={`Analyse de ${r.name}`} value={r.mode} onChange={(e) => one(r, { mode: e.target.value })} className={INPUT}><option value="complet">complète</option><option value="métadonnées">métadonnées</option></select>
                  {r.held > 0 && <button type="button" className="mt-0.5 block text-[11px] text-cyan hover:underline" onClick={() => release.mutate(r.id)}>analyser les {r.held} gardés</button>}
                </td>
                <td className="px-2 py-1.5 text-right font-mono tabular-nums">{formatNumber(r.per_day, 1)}</td>
                <td className="px-2 py-1.5">
                  {["paused", "retired"].includes(r.status)
                    ? <Button tone="ghost" onClick={() => change.mutate({ ids: [r.id], status: "resume" })}>Reprendre</Button>
                    : <Button tone="ghost" onClick={() => change.mutate({ ids: [r.id], status: "paused" })}>Pause</Button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
