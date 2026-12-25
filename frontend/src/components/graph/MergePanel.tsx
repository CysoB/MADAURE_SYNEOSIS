"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useDeferredValue, useState } from "react";
import { toast } from "sonner";

import { Badge, Button, Panel } from "@/components/ui/primitives";
import { api, type Schemas, unwrap } from "@/lib/api";

/** Merge, split and undo. Every change keeps a snapshot, so it can be taken back. */
export function MergePanel({ entity, onOpen }: { entity: Schemas["EntityOut"]; onOpen: (id: string) => void }) {
  const client = useQueryClient();
  const [search, setSearch] = useState("");
  const [surface, setSurface] = useState("");
  const q = useDeferredValue(search.trim());
  const refresh = () => void client.invalidateQueries();
  const onError = (e: Error) => toast.error(e.message);

  const found = useQuery({
    queryKey: ["merge-search", q],
    enabled: q.length > 1,
    queryFn: () => unwrap(api.GET("/entities", { params: { query: { q, limit: 6 } } })),
  });
  const history = useQuery({
    queryKey: ["merges", entity.id],
    queryFn: () => unwrap(api.GET("/entities/merges", { params: { query: { entity_id: entity.id } } })),
  });
  const merge = useMutation({
    mutationFn: (other: string) =>
      unwrap(api.POST("/entities/{entity_id}/merge", {
        params: { path: { entity_id: other } },
        body: { into: entity.id, reason: "même acteur selon l'analyste" },
      })),
    onSuccess: (row) => { toast.success(`${row.merged} fusionnée dans ${row.kept}`); setSearch(""); refresh(); },
    onError,
  });
  const undo = useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/entities/merges/{merge_id}/undo", { params: { path: { merge_id: id } } })),
    onSuccess: (row) => { toast.success(`Fusion de ${row.merged} annulée`); refresh(); },
    onError,
  });
  const split = useMutation({
    mutationFn: () =>
      unwrap(api.POST("/entities/{entity_id}/split", { params: { path: { entity_id: entity.id } }, body: { surface } })),
    onSuccess: (row) => { toast.success(`${row.name} séparée`); setSurface(""); refresh(); onOpen(row.id); },
    onError,
  });
  const others = (found.data?.items ?? []).filter((e) => e.id !== entity.id);
  const field = "w-full rounded-md border border-line bg-raised px-2 py-1 text-[11px]";
  return (
    <Panel title="Fusionner ou séparer" className="hidden max-h-64 min-h-0 lg:flex">
      <div className="h-full space-y-2 overflow-y-auto p-2 text-[11px]">
        <input className={field} value={search} onChange={(e) => setSearch(e.target.value)}
          placeholder={`Doublon de ${entity.name}`} aria-label="Chercher un doublon" />
        {q.length > 1 && others.map((e) => (
          <p key={e.id} className="flex items-center justify-between gap-2">
            <span className="truncate">{e.name} <span className="text-faint">{e.type} · {e.mention_count}</span></span>
            <Button tone="ghost" disabled={merge.isPending} onClick={() => merge.mutate(e.id)}>Fusionner ici</Button>
          </p>
        ))}
        {entity.aliases.length > 0 && (
          <div className="flex gap-1.5">
            <select className={field} value={surface} onChange={(e) => setSurface(e.target.value)} aria-label="Nom à séparer">
              <option value="">Séparer un nom…</option>
              {entity.aliases.map((a) => <option key={a}>{a}</option>)}
            </select>
            <Button disabled={!surface || split.isPending} onClick={() => split.mutate()}>Séparer</Button>
          </div>
        )}
        <ul className="space-y-1">
          {(history.data ?? []).map((m) => (
            <li key={m.id} className="flex items-center justify-between gap-2 text-muted">
              <span className="truncate" title={m.reason}>{m.merged} → {m.kept} · {m.mentions} mention(s) · {m.actor}</span>
              {m.undone_at ? <Badge>annulée</Badge> : (
                <Button tone="ghost" disabled={undo.isPending} onClick={() => undo.mutate(m.id)}>Annuler</Button>
              )}
            </li>
          ))}
        </ul>
      </div>
    </Panel>
  );
}
