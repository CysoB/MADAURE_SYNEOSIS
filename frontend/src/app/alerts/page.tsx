"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";

import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { API_BASE, api, unwrap, type EventDetail } from "@/lib/api";
import { CORPUS_START } from "@/lib/corpus";
import { formatUtc } from "@/lib/format";
import { category } from "@/lib/taxonomy";

type Alert = {
  id: string;
  title: string;
  body: string;
  severity: string;
  status: string;
  rule: string;
  created_at: string;
  occurrences: number;
  payload: Record<string, unknown>;
};
type Page = { items: Alert[]; total: number; open: number; ntfy_configured: boolean };

const SEVERITY: Record<string, string> = {
  critical: "Critique",
  high: "Élevée",
  moderate: "Modérée",
  warning: "Modérée",
  low: "Faible",
  info: "Information",
};

function text(payload: Record<string, unknown> | undefined, key: string): string | null {
  const value = payload?.[key];
  return typeof value === "string" && value.length > 0 ? value : null;
}

function AlertsView() {
  const params = useSearchParams();
  const client = useQueryClient();
  const [status, setStatus] = useState("");
  const [severity, setSeverity] = useState("");
  const [country, setCountry] = useState("");
  const [sort, setSort] = useState("severity");
  const [selectedId, setSelectedId] = useState<string | null>(params.get("alert"));
  const alerts = useQuery({
    queryKey: ["alerts", status, severity, country, sort],
    queryFn: async () => {
      const query = new URLSearchParams({ limit: "100", sort });
      if (status) query.set("status", status);
      if (severity) query.set("severity", severity);
      if (country) query.set("country", country);
      const response = await fetch(`${API_BASE}/alerts?${query}`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<Page>;
    },
    refetchInterval: 8_000,
  });
  const patch = useMutation({
    mutationFn: ({ id, next }: { id: string; next: string }) =>
      unwrap(api.PATCH("/alerts/{alert_id}" as never, { params: { path: { alert_id: id } }, body: { status: next } } as never)),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["alerts"] }),
  });
  const items = useMemo(() => alerts.data?.items ?? [], [alerts.data]);
  const groups = useMemo(() => {
    const map = new Map<string, Alert[]>();
    for (const alert of items) {
      const key = text(alert.payload, "event_id") ?? alert.id;
      map.set(key, [...(map.get(key) ?? []), alert]);
    }
    return [...map.values()];
  }, [items]);
  const selected = items.find((a) => a.id === selectedId) ?? null;
  const eventId = text(selected?.payload, "event_id");
  const event = useQuery({
    queryKey: ["alert-event", eventId],
    enabled: !!eventId,
    queryFn: () => unwrap(api.GET("/events/{event_id}", { params: { path: { event_id: eventId! } } })),
  });
  const from = CORPUS_START.toISOString();

  return (
    <div className="grid h-full min-h-0 grid-cols-1 gap-3 overflow-hidden p-3 lg:grid-cols-[minmax(0,1fr)_24rem]">
      <div className="flex min-h-0 flex-col gap-3">
        <div className="flex shrink-0 flex-wrap items-center gap-2 text-xs">
          <Badge tone="amber">{alerts.data?.open ?? 0} nouvelles</Badge>
          {["", "new", "read", "handled", "archived"].map((s) => (
            <Button key={s || "all"} tone={status === s ? "primary" : "ghost"} onClick={() => setStatus(s)}>
              {s === "" ? "ouvertes" : s === "new" ? "non lues" : s === "read" ? "lues" : s === "handled" ? "traitées" : "archivées"}
            </Button>
          ))}
          <select value={severity} onChange={(e) => setSeverity(e.target.value)} className="rounded border border-line bg-raised px-2 py-1">
            <option value="">Toutes gravités</option>
            <option value="critical">Critique</option>
            <option value="high">Élevée</option>
            <option value="moderate">Modérée</option>
            <option value="low">Faible</option>
            <option value="info">Information</option>
          </select>
          <input value={country} onChange={(e) => setCountry(e.target.value.toUpperCase())} placeholder="Pays" className="w-16 rounded border border-line bg-raised px-2 py-1" />
          <select value={sort} onChange={(e) => setSort(e.target.value)} className="rounded border border-line bg-raised px-2 py-1">
            <option value="severity">Urgence</option>
            <option value="date">Date</option>
          </select>
        </div>
        <Panel title="Que s'est-il passé" className="min-h-0 flex-1 overflow-hidden">
          <ul className="h-full space-y-2 overflow-y-auto p-3">
            {groups.length === 0 && <Empty>Aucune alerte pour ces filtres.</Empty>}
            {groups.map((group) => {
              const alert = group[0];
              return (
                <li key={alert.id}>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedId(alert.id);
                      if (alert.status === "new") patch.mutate({ id: alert.id, next: "read" });
                    }}
                    className={`w-full rounded-lg border p-3 text-left text-sm ${selectedId === alert.id ? "border-cyan" : "border-line"}`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone={alert.severity === "critical" ? "red" : alert.severity === "high" ? "amber" : "muted"}>
                        {SEVERITY[alert.severity] ?? alert.severity}
                      </Badge>
                      <Badge>{alert.status === "new" ? "non lue" : alert.status}</Badge>
                      <span className="text-[11px] text-faint">{text(alert.payload, "country") ?? "pays non établi"}</span>
                      <span className="ml-auto font-mono text-[10px] text-faint">{formatUtc(alert.created_at, false)}</span>
                    </div>
                    <p className="mt-1">{alert.title}</p>
                    <p className="mt-1 text-xs text-muted">{text(alert.payload, "reason") ?? alert.body}</p>
                    {group.length > 1 && <p className="mt-1 text-[11px] text-faint">{group.length} alertes regroupées pour le même événement</p>}
                  </button>
                </li>
              );
            })}
          </ul>
        </Panel>
      </div>
      <Panel title="Pourquoi, et où lire" className="min-h-0 overflow-y-auto">
        {!selected && <Empty>Sélectionnez une alerte.</Empty>}
        {selected && (
          <div className="space-y-3 p-3 text-sm">
            <h2 className="text-base leading-snug">{selected.title}</h2>
            <p className="text-xs text-muted">{text(selected.payload, "summary") ?? selected.body}</p>
            <dl className="grid grid-cols-2 gap-2 text-xs">
              <div><dt className="text-faint">Gravité</dt><dd>{SEVERITY[selected.severity] ?? selected.severity}</dd></div>
              <div><dt className="text-faint">Confiance</dt><dd>{text(selected.payload, "confidence") ?? "non calculée"}</dd></div>
              <div><dt className="text-faint">Urgence</dt><dd>{text(selected.payload, "urgency") ?? "inconnue"}</dd></div>
              <div><dt className="text-faint">Catégorie</dt><dd>{category(text(selected.payload, "category")).label}</dd></div>
              <div><dt className="text-faint">Événement</dt><dd>{formatUtc(text(selected.payload, "event_time"))}</dd></div>
              <div><dt className="text-faint">Publication</dt><dd>{formatUtc(text(selected.payload, "published_at"))}</dd></div>
              <div><dt className="text-faint">Collecte</dt><dd>{formatUtc(text(selected.payload, "collected_at"))}</dd></div>
              <div><dt className="text-faint">Sources indépendantes</dt><dd>{String(selected.payload.independent_origins ?? "—")}</dd></div>
            </dl>
            <p className="text-xs">{text(selected.payload, "reason")}</p>
            <div className="flex flex-wrap gap-1">
              <Button onClick={() => patch.mutate({ id: selected.id, next: selected.status === "new" ? "read" : "new" })}>
                {selected.status === "new" ? "Marquer lue" : "Marquer non lue"}
              </Button>
              <Button onClick={() => patch.mutate({ id: selected.id, next: "archived" })}>Archiver</Button>
            </div>
            <AlertLinks eventId={eventId} detail={event.data} from={from} />
          </div>
        )}
      </Panel>
    </div>
  );
}

function AlertLinks({ eventId, detail, from }: { eventId: string | null; detail: EventDetail | undefined; from: string }) {
  if (!eventId) return <p className="text-xs text-faint">Cette alerte n&apos;est pas reliée à un événement.</p>;
  return (
    <div className="space-y-2 border-t border-line pt-3 text-xs">
      <Link className="block text-cyan hover:underline" href={`/events?event=${eventId}&from=${encodeURIComponent(from)}`}>Ouvrir la fiche événement</Link>
      <Link className="block text-cyan hover:underline" href={`/map?event=${eventId}&from=${encodeURIComponent(from)}`}>Voir sur la carte</Link>
      <Link className="block text-cyan hover:underline" href={`/graph?event=${eventId}`}>Relations dans le graphe</Link>
      <Link className="block text-cyan hover:underline" href={`/correlations?event=${eventId}`}>Événements liés</Link>
      <Link className="block text-cyan hover:underline" href={`/media?event=${eventId}`}>Comparaison des médias</Link>
      {detail?.entities.map((entity) => (
        <Link key={entity.id} className="block text-cyan hover:underline" href={`/graph?entity=${entity.id}`}>{entity.name}</Link>
      ))}
      {detail?.claims.slice(0, 4).map((claim) => (
        <p key={claim.id} className="text-muted">{claim.text}</p>
      ))}
      {detail?.sources.flatMap((group) => group.documents).slice(0, 5).map((doc) => (
        <p key={doc.id} className="truncate">
          {doc.url ? <a href={doc.url} target="_blank" rel="noopener noreferrer" className="hover:text-cyan">{doc.source_name} — {doc.title}</a> : `${doc.source_name} — ${doc.title}`}
        </p>
      ))}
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
