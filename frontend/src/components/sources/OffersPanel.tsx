"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { Badge, Button, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";

type Suggestion = { source_id: string; name: string; why: string; action: "paused" | "basse"; sentence: string };

/** Sources proposed and changes suggested. Nothing happens without a click. */
export function OffersPanel() {
  const client = useQueryClient();
  const offers = useQuery({ queryKey: ["offers"], queryFn: () => unwrap(api.GET("/flow/offers")) });
  const refresh = () => {
    for (const key of ["offers", "sources", "source-controls"]) void client.invalidateQueries({ queryKey: [key] });
  };
  const decide = useMutation({
    mutationFn: ({ id, accept }: { id: string; accept: boolean }) =>
      unwrap(api.POST("/flow/proposals/{proposal_id}", { params: { path: { proposal_id: id } }, body: { accept } })) as Promise<unknown> as Promise<{ source_id?: string; health_ok?: boolean; health_detail?: string; retired: string[] }>,
    onSuccess: (done) => {
      refresh();
      if (!done.source_id) return;
      if (done.health_ok) toast.success(`${done.source_id} ajoutée en probation`, { description: done.retired.length ? `${done.retired.length} ancienne(s) source(s) retirée(s), articles gardés.` : undefined });
      else toast.warning(`${done.source_id} ajoutée, mais elle ne répond pas`, { description: done.health_detail });
    },
    onError: (e) => toast.error((e as Error).message),
  });
  const apply = useMutation({
    mutationFn: (s: Suggestion) => unwrap(api.PATCH("/flow/sources", { body: s.action === "paused" ? { ids: [s.source_id], control: {}, status: "paused" } : { ids: [s.source_id], control: { priority: "basse" } as never } })),
    onSuccess: refresh,
    onError: (e) => toast.error((e as Error).message),
  });
  const proposals = offers.data?.proposals ?? [], suggestions = (offers.data?.suggestions ?? []) as unknown as Suggestion[];
  return (
    <div className="grid items-start gap-3 lg:grid-cols-2">
      <Panel title={`Sources proposées · ${proposals.length}`}>
        <ul className="max-h-80 divide-y divide-line/50 overflow-y-auto text-xs" data-testid="proposals">
          {offers.isSuccess && !proposals.length && <li className="px-3 py-4 text-muted">Toutes les propositions ont été traitées.</li>}
          {proposals.map((p) => (
            <li key={p.id} className="flex items-start gap-3 px-3 py-2">
              <div className="min-w-0 flex-1">
                <p>{p.title} {p.kind === "replace" && <Badge tone="cyan">remplacement</Badge>}</p>
                <p className="text-[11px] leading-snug text-muted">{p.reason}</p>
              </div>
              <Button disabled={decide.isPending} onClick={() => decide.mutate({ id: p.id, accept: true })}>Accepter</Button>
              <Button tone="ghost" disabled={decide.isPending} onClick={() => decide.mutate({ id: p.id, accept: false })}>Écarter</Button>
            </li>
          ))}
        </ul>
      </Panel>
      <Panel title={`Suggestions · ${suggestions.length}`}>
        <ul className="max-h-80 divide-y divide-line/50 overflow-y-auto text-xs" data-testid="suggestions">
          {offers.isSuccess && !suggestions.length && <li className="px-3 py-4 text-muted">Aucune source à revoir.</li>}
          {suggestions.map((s) => (
            <li key={s.source_id} className="flex items-center gap-3 px-3 py-2">
              <div className="min-w-0 flex-1">
                <p>{s.name} <Badge tone={s.why === "échec" ? "red" : "amber"}>{s.why}</Badge></p>
                <p className="text-[11px] text-muted">{s.sentence}</p>
              </div>
              <Button disabled={apply.isPending} onClick={() => apply.mutate(s)}>{s.action === "paused" ? "Mettre en pause" : "Priorité basse"}</Button>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}
