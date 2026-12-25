"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { Button, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";

/** Redundant Arabic sources. A proposal: collection only stops when someone clicks. */
export function PausePanel() {
  const client = useQueryClient();
  const rows = useQuery({ queryKey: ["pauses"], queryFn: () => unwrap(api.GET("/sources/pauses")) });
  const pause = useMutation({
    mutationFn: (id: string) => unwrap(api.PATCH("/sources/{source_id}/status", { params: { path: { source_id: id } }, body: { status: "paused" } })),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["pauses"] });
      void client.invalidateQueries({ queryKey: ["sources"] });
    },
    onError: (e) => toast.error((e as Error).message),
  });
  if (!rows.data?.length) return null;
  return (
    <Panel title={`Sources arabes redondantes · ${rows.data.length} pause(s) proposée(s)`}>
      <p className="px-3 pt-2 text-xs text-muted">Même pays et même type d’éditeur que trois sources plus utiles. Les documents déjà collectés restent.</p>
      <ul className="max-h-60 divide-y divide-line/60 overflow-y-auto text-xs" data-testid="pause-proposals">
        {rows.data.map((r) => (
          <li key={r.source_id} className="flex flex-wrap items-center gap-2 px-3 py-1.5">
            <span className="min-w-44">{r.name} <span className="font-mono text-[10px] text-faint">{r.country ?? "—"}</span></span>
            <span className="min-w-0 flex-1 text-muted">{r.reason}</span>
            <Button tone="ghost" disabled={pause.isPending} onClick={() => pause.mutate(r.source_id)}>Mettre en pause</Button>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
