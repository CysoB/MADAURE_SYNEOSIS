"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";

type Alert = {
  id: string;
  title: string;
  body: string;
  severity: string;
  status: string;
  rule: string;
  created_at: string;
};
type Page = { items: Alert[]; total: number; open: number; ntfy_configured: boolean };

function AlertsView() {
  const params = useSearchParams();
  const focus = params.get("alert");
  const client = useQueryClient();
  const [status, setStatus] = useState("");
  const alerts = useQuery({
    queryKey: ["alerts", status],
    queryFn: () =>
      unwrap(api.GET("/alerts" as never, { params: { query: { status: status || undefined } } } as never)) as Promise<Page>,
    refetchInterval: 8_000,
  });
  const patch = useMutation({
    mutationFn: ({ id, next }: { id: string; next: string }) =>
      unwrap(api.PATCH("/alerts/{alert_id}" as never, { params: { path: { alert_id: id } }, body: { status: next } } as never)),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["alerts"] }),
  });

  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="amber">{alerts.data?.open ?? 0} ouvertes</Badge>
        <Badge tone={alerts.data?.ntfy_configured ? "green" : "muted"}>
          {alerts.data?.ntfy_configured ? "ntfy connecté" : "ntfy absent"}
        </Badge>
        {["", "new", "read", "handled", "ignored"].map((s) => (
          <Button key={s || "all"} tone={status === s ? "primary" : "ghost"} onClick={() => setStatus(s)}>
            {s || "toutes"}
          </Button>
        ))}
      </div>
      <Panel title="Centre d'alertes">
        <ul className="space-y-2 p-3">
          {(alerts.data?.items ?? []).length === 0 && <Empty>Aucune alerte.</Empty>}
          {(alerts.data?.items ?? []).map((alert) => (
            <li
              key={alert.id}
              className={`rounded-lg border p-3 text-sm ${focus === alert.id ? "border-cyan" : "border-line"}`}
            >
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={alert.severity === "critical" ? "red" : alert.severity === "warning" ? "amber" : "muted"}>
                  {alert.severity}
                </Badge>
                <Badge>{alert.status}</Badge>
                <span className="font-mono text-[11px] text-faint">{alert.rule}</span>
              </div>
              <p className="mt-1">{alert.title}</p>
              <p className="text-xs text-muted">{alert.body}</p>
              <div className="mt-2 flex gap-1">
                {(["read", "handled", "ignored"] as const).map((next) => (
                  <Button key={next} onClick={() => patch.mutate({ id: alert.id, next })}>
                    {next}
                  </Button>
                ))}
              </div>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <AlertsView />
    </Suspense>
  );
}
