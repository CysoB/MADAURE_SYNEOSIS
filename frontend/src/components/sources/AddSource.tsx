"use client";

import { useMutation } from "@tanstack/react-query";
import { Plus, Search } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { INPUT } from "@/components/flow/fields";
import { Badge, Button, Panel } from "@/components/ui/primitives";
import { api, type Schemas, unwrap } from "@/lib/api";
import { formatUtc } from "@/lib/format";
import { cn } from "@/lib/utils";

type Entry = { id: string; name: string; kind: string; url: string; language: string; country: string | null; reliability: string; source_kind: string; license: string } & Record<string, unknown>;
type Feed = { entries: number; last_at: string | null; titles: string[] };

const FIELDS: [keyof Entry & string, string, string][] = [
  ["name", "Nom", "col-span-2"], ["id", "Identifiant", ""], ["language", "Langue", ""], ["country", "Pays", ""],
  ["reliability", "Fiabilité, de A à F", ""], ["license", "Conditions d’usage", "col-span-2"],
];

/** Address, then what the site answers, then the sheet to confirm. A refusal ends there. */
export function AddSource({ onDone }: { onDone: () => void }) {
  const [url, setUrl] = useState("");
  const [entry, setEntry] = useState<Entry | null>(null);
  const look = useMutation({
    mutationFn: () => unwrap(api.POST("/flow/discover", { body: { url } })),
    onSuccess: (found: Schemas["Discovered"]) => setEntry((found.entry as Entry | null) ?? null),
    onError: (e) => toast.error((e as Error).message),
  });
  const add = useMutation({
    mutationFn: () => unwrap(api.POST("/flow/sources", { body: { ...entry, country: entry?.country || null } as never })) as Promise<unknown> as Promise<{ id: string; health_ok: boolean; health_detail: string }>,
    onSuccess: (done) => {
      toast.success(`${done.id} ajoutée en probation`, { description: done.health_ok ? "Le flux répond." : `Le flux ne répond pas : ${done.health_detail}` });
      setEntry(null);
      setUrl("");
      look.reset();
      onDone();
    },
    onError: (e) => toast.error((e as Error).message),
  });
  const found = look.data, feed = found?.feed as Feed | null | undefined;
  return (
    <Panel title="Ajouter une source">
      <form className="flex flex-wrap items-end gap-2 p-3" onSubmit={(e) => { e.preventDefault(); setEntry(null); look.mutate(); }}>
        <label className="min-w-[260px] flex-1 text-xs">
          Adresse du site ou du flux
          <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://www.exemple.org" className={cn(INPUT, "mt-1 block w-full")} />
        </label>
        <Button tone="primary" type="submit" disabled={url.trim().length < 4 || look.isPending}><Search className="size-3.5" aria-hidden /> {look.isPending ? "Recherche du flux…" : "Chercher le flux"}</Button>
      </form>
      {found && !found.ok && (
        <p className="border-t border-line px-3 py-2 text-xs" role="status" data-testid="discover-refused">
          <Badge tone={found.refused ? "red" : "amber"}>{found.refused ? "refus" : "pas de flux"}</Badge> {found.reason}
          {found.refused && <span className="text-muted"> Synoesis ne contourne pas un refus : choisir une autre source.</span>}
        </p>
      )}
      {found?.ok && entry && (
        <div className="space-y-3 border-t border-line p-3" data-testid="discover-found">
          <p className="text-xs">
            <Badge tone="green">{entry.kind === "sitemap" ? "plan de site trouvé" : "flux trouvé"}</Badge> <span className="font-mono text-[11px] text-muted">{entry.url}</span>
            <span className="text-muted"> · robots.txt l’autorise · {feed?.entries} articles{feed?.last_at ? `, le dernier le ${formatUtc(feed.last_at)}` : ""}</span>
          </p>
          <ul className="space-y-0.5 text-xs text-muted">{feed?.titles.slice(0, 3).map((t) => <li key={t} dir="auto">{t}</li>)}</ul>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-6">
            {FIELDS.map(([key, label, width]) => (
              <label key={key} className={cn("text-[11px] text-muted", width)}>
                {label}
                <input value={String(entry[key] ?? "")} onChange={(e) => setEntry({ ...entry, [key]: e.target.value })} className={cn(INPUT, "mt-0.5 block w-full")} />
              </label>
            ))}
            <label className="text-[11px] text-muted">
              Type
              <select value={entry.source_kind} onChange={(e) => setEntry({ ...entry, source_kind: e.target.value })} className={cn(INPUT, "mt-0.5 block w-full")}>
                {["média", "agence", "officiel", "ONG"].map((k) => <option key={k}>{k}</option>)}
              </select>
            </label>
          </div>
          <div className="flex items-center gap-2">
            <Button tone="primary" disabled={add.isPending || !entry.id || !entry.name || !entry.license} onClick={() => add.mutate()}><Plus className="size-3.5" aria-hidden /> {add.isPending ? "Ajout…" : "Ajouter en probation"}</Button>
            <Button tone="ghost" onClick={() => { setEntry(null); look.reset(); }}>Annuler</Button>
          </div>
        </div>
      )}
    </Panel>
  );
}
