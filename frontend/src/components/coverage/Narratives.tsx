"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { OriginBadge, Translated } from "@/components/translation/Translated";
import { Badge, Empty, ExternalLink, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";
import { formatUtc } from "@/lib/format";

/** Statements repeated by several sources, or near-identical posts. Neither proves that anyone coordinates. */
export function Narratives({ eventId, coordinated = false, hideEmpty = false }: { eventId?: string; coordinated?: boolean; hideEmpty?: boolean }) {
  const rows = useQuery({
    queryKey: ["narratives", eventId, coordinated],
    queryFn: () => unwrap(api.GET("/narratives", { params: { query: { event_id: eventId, coordinated: eventId ? undefined : coordinated, limit: 20 } } })),
  });
  if (hideEmpty && !rows.data?.length) return null;
  return (
    <Panel title={coordinated ? "Publications presque identiques" : "Récits repris par plusieurs sources, 7 jours"}>
      {rows.isError && <Empty>Récits indisponibles.</Empty>}
      {rows.isSuccess && !rows.data.length && (
        <Empty>{coordinated ? "Aucun groupe de publications presque identiques cette semaine." : "Aucune affirmation reprise par trois sources ou plus cette semaine."}</Empty>
      )}
      <ul className="divide-y divide-line/60">
        {(rows.data ?? []).map((n) => (
          <li key={n.id} className="space-y-1 px-3 py-2 text-xs">
            <p className="text-sm"><Translated text={n.title} /></p>
            <p className="text-muted">
              {n.sources.length} {n.coordination ? "comptes" : "sources"} · du {formatUtc(n.first_at)} au {formatUtc(n.last_at)}
              {!n.title_model && !n.coordination && " · titre : mots d’une source"}
            </p>
            {n.coordination && (
              <p className="rounded border border-amber/40 bg-amber/5 px-2 py-1" role="note">
                {String(n.coordination.posts)} publications en {String(n.coordination.minutes)} minutes. {String(n.coordination.warning)}
              </p>
            )}
            <ul>
              {n.documents.slice(0, 5).map((d) => (
                <li key={d.id}><OriginBadge language={d.language} /> <ExternalLink href={d.url}><Translated text={d.title} language={d.language} /></ExternalLink> <span className="text-faint">{d.source}</span></li>
              ))}
            </ul>
            {!eventId && n.events.map((e) => <Badge key={e.id} className="mr-1"><Link href={`/events?event=${e.id}`}>{e.title.slice(0, 70)}</Link></Badge>)}
          </li>
        ))}
      </ul>
    </Panel>
  );
}
