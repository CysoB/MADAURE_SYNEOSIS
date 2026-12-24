"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { CategoryBadge } from "@/components/ui/badges";
import { ExportButtons } from "@/components/ui/Export";
import { Badge, Empty, ExternalLink, Panel } from "@/components/ui/primitives";
import { RatingBadge } from "@/components/ui/rating";
import { Skeleton } from "@/components/ui/Skeleton";
import { API_BASE, type Schemas, api, unwrap } from "@/lib/api";
import { formatUtc } from "@/lib/format";

/** Brief of one watchlist, rewritten when its facts change. Every version stays readable. */
export function LivingBriefPanel({ id }: { id: string }) {
  const [version, setVersion] = useState<number>();
  const versions = useQuery({
    queryKey: ["living-versions", id],
    queryFn: () => unwrap(api.GET("/watchlists/{watchlist_id}/briefs", { params: { path: { watchlist_id: id } } })),
  });
  const brief = useQuery({
    queryKey: ["living-brief", id, version],
    queryFn: async (): Promise<Schemas["LivingBrief"] | null> => {
      const response = await fetch(`${API_BASE}/watchlists/${id}/brief${version ? `?version=${version}` : ""}`);
      if (response.status === 404) return null; // none produced yet: a state, not an error
      if (!response.ok) throw new Error(String(response.status));
      return response.json();
    },
  });
  const data = brief.data;
  return (
    <Panel
      title="Brief vivant"
      actions={
        data && (
          <span className="flex items-center gap-2 text-xs">
            <select aria-label="Version" value={version ?? data.version} onChange={(e) => setVersion(Number(e.target.value))} className="rounded border border-line bg-raised px-2 py-0.5">
              {(versions.data ?? []).map((v) => <option key={v.version} value={v.version}>v{v.version} · {formatUtc(v.generated_at)}</option>)}
            </select>
            <ExportButtons kind="watchlist" id={id} version={version} />
          </span>
        )
      }
    >
      <div data-testid="living-brief">
        {brief.isLoading && <Skeleton lines={4} label="Lecture du brief" />}
        {brief.isError && <Empty>Brief indisponible.</Empty>}
        {data === null && <Empty>Aucun brief produit pour cette watchlist. Il le sera quand un fait vérifiable y correspondra.</Empty>}
        {data && (
          <>
            <ul className="divide-y divide-line/60">
              {(data.facts ?? []).map((f) => (
                <li key={f.event_id} className="space-y-1 px-3 py-2 text-sm">
                  <p className="flex flex-wrap items-center gap-1.5">
                    <CategoryBadge value={f.category} />
                    <RatingBadge rating={f.rating} />
                    {f.is_new && <Badge tone="cyan">nouveau</Badge>}
                  </p>
                  <p dir="auto"><a href={`/events?event=${f.event_id}`} className="hover:text-cyan">{f.sentence}</a></p>
                  <p className="text-[11px] text-muted">
                    {f.citations.map((c) => <span key={c.chunk_id} className="mr-2"><ExternalLink href={c.url}>{c.source_id}</ExternalLink> {c.published_at ? formatUtc(c.published_at) : "(sans date de publication)"}</span>)}
                  </p>
                </li>
              ))}
            </ul>
            <p className="px-3 py-2 text-[11px] text-muted">
              {formatUtc(data.window_from)} au {formatUtc(data.window_to)} · {(data.added ?? []).length} ajout(s), {(data.dropped ?? []).length} sortie(s) depuis la version précédente
              {data.removed ? ` · ${data.removed} phrase(s) retirée(s) au contrôle` : ""}{data.note ? ` · ${data.note}` : ""}
            </p>
          </>
        )}
      </div>
    </Panel>
  );
}
