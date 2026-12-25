"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { Badge, Button, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";

/** Proposals only: a source leaves probation when someone clicks, never by itself. */
export function ProbationPanel() {
  const client = useQueryClient();
  const [left, setLeft] = useState<Set<string>>(new Set()); // unticked by the user
  const [all, setAll] = useState(false);
  const proposals = useQuery({ queryKey: ["probation"], queryFn: () => unwrap(api.GET("/sources/probation")) });
  const activate = useMutation({
    mutationFn: (ids: string[]) => unwrap(api.POST("/sources/probation/activate", { body: { source_ids: ids } })),
    onSuccess: (done) => {
      toast.success(`${done.length} source(s) activée(s)`);
      void client.invalidateQueries({ queryKey: ["probation"] });
      void client.invalidateQueries({ queryKey: ["sources"] });
    },
    onError: (e) => toast.error((e as Error).message),
  });
  const rows = proposals.data ?? [];
  const ready = rows.filter((r) => r.ready);
  const chosen = ready.filter((r) => !left.has(r.source_id)).map((r) => r.source_id);
  const shown = all ? rows : ready;
  return (
    <Panel
      title={`Sorties de probation · ${ready.length} proposée(s) sur ${rows.length}`}
      actions={
        <span className="flex gap-1.5">
          <Button tone="ghost" onClick={() => setAll((v) => !v)}>{all ? "Proposées seulement" : "Voir ce qui manque aux autres"}</Button>
          <Button tone="primary" disabled={!chosen.length || activate.isPending} onClick={() => activate.mutate(chosen)}>
            Activer les {chosen.length} cochées
          </Button>
        </span>
      }
    >
      {proposals.isError && <p className="p-3 text-xs text-red">{(proposals.error as Error).message}</p>}
      {proposals.isSuccess && !shown.length && (
        <p className="p-3 text-xs text-muted">Aucune source ne remplit encore les conditions. Rien n’est activé sans votre clic.</p>
      )}
      <ul className="max-h-72 divide-y divide-line/60 overflow-y-auto text-xs">
        {shown.map((r) => (
          <li key={r.source_id} className="flex flex-wrap items-center gap-2 px-3 py-1.5">
            <label className="flex min-w-52 items-center gap-2">
              <input
                type="checkbox"
                disabled={!r.ready}
                checked={r.ready && !left.has(r.source_id)}
                onChange={() =>
                  setLeft((s) => {
                    const next = new Set(s);
                    if (!next.delete(r.source_id)) next.add(r.source_id);
                    return next;
                  })
                }
              />
              {r.name}
              <span className="font-mono text-[10px] text-faint">{r.language ?? "—"} · {r.country ?? "—"}</span>
            </label>
            <span className="font-mono text-[11px] text-muted">
              {r.days_without_failure} j sans échec · {r.documents} docs · corroboré{" "}
              {r.corroborated_share === null ? "non mesuré" : `${Math.round(r.corroborated_share * 100)} %`}
            </span>
            {r.missing.map((m) => <Badge key={m} tone="amber">{m}</Badge>)}
          </li>
        ))}
      </ul>
    </Panel>
  );
}
