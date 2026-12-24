"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import Link from "next/link";

import { ExportButtons } from "@/components/ui/Export";
import { Badge, Button, Empty, ExternalLink, Panel, type Tone } from "@/components/ui/primitives";
import { RatingBadge } from "@/components/ui/rating";
import { api, unwrap } from "@/lib/api";
import { formatUtc } from "@/lib/format";
import { category } from "@/lib/taxonomy";

const SEVERITY: Record<string, { label: string; tone: Tone }> = {
  critical: { label: "critique", tone: "red" },
  high: { label: "élevée", tone: "red" },
  moderate: { label: "modérée", tone: "amber" },
  low: { label: "faible", tone: "muted" },
  info: { label: "information", tone: "muted" },
};

export function DailyBrief() {
  const brief = useQuery({
    queryKey: ["daily-brief"],
    queryFn: () => unwrap(api.GET("/briefs/daily")),
    refetchInterval: (query) => (query.state.data?.status === "generating" ? 5_000 : 300_000),
  });
  const refresh = useMutation({
    mutationFn: () => unwrap(api.POST("/briefs/daily/refresh")),
    onSuccess: () => setTimeout(() => void brief.refetch(), 20_000),
  });
  const data = brief.data;
  return (
    <Panel
      title="Brief du jour"
      className="shrink-0"
      actions={
        <span className="flex items-center gap-2 text-[11px] text-muted">
          {data?.generated_at && <>24 heures avant le {formatUtc(data.generated_at)}</>}
          {data?.stale && <Badge tone="amber">ancien</Badge>}
          {data?.status === "ready" && <ExportButtons kind="brief" id="latest" />}
          <Button tone="ghost" onClick={() => refresh.mutate()} disabled={refresh.isPending || refresh.isSuccess} aria-label="Régénérer le brief">
            <RefreshCw className="size-3.5" />
          </Button>
        </span>
      }
    >
      <div className="grid max-h-80 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]" data-testid="daily-brief">
        <div>
          {brief.isError && <Empty>Brief indisponible : l&apos;API ne répond pas.</Empty>}
          {data?.status === "generating" && <Empty>Première rédaction en cours…</Empty>}
          {data?.status === "empty" && <Empty>{data.generated_at ? "Aucun fait vérifiable n'a été rapporté sur la période." : "Aucun brief n'a encore été produit."}</Empty>}
          <ol className="space-y-2">
            {(data?.facts ?? []).map((fact) => (
              <li key={fact.event_id} className="border-l-2 border-line-strong pl-2.5">
                <p className="text-sm leading-relaxed">
                  {fact.sentence}{" "}
                  {fact.citations.map((c, i) => (
                    <ExternalLink key={c.chunk_id} href={c.url} className="mr-1 font-mono text-[11px] text-cyan">[{i + 1} {c.source_id}]</ExternalLink>
                  ))}
                </p>
                <div className="mt-1 flex flex-wrap items-center gap-1.5">
                  <RatingBadge rating={fact.rating} />
                  <Badge tone={SEVERITY[fact.severity]?.tone}>gravité {SEVERITY[fact.severity]?.label ?? fact.severity}</Badge>
                  {fact.is_new && <Badge tone="cyan">nouveau</Badge>}
                  {fact.verdict === "weak" && <Badge tone="amber">preuve partielle</Badge>}
                  {!fact.generated && <Badge title="Le modèle de rédaction n'était pas disponible">texte de la source</Badge>}
                  <Link href={`/events?event=${fact.event_id}`} className="text-[11px] text-cyan hover:underline">
                    {category(fact.category).label}{fact.country_code ? ` · ${fact.country_code}` : ""} · fiche
                  </Link>
                </div>
              </li>
            ))}
          </ol>
          {data?.note && <p className="mt-2 text-[11px] text-muted">{data.note}</p>}
          {!!data?.removed && <p className="mt-1 text-[11px] text-muted">{data.removed} phrase(s) retirée(s) faute de preuve.</p>}
        </div>
        <section>
          <h3 className="mb-1.5 text-xs font-medium text-muted">Ce qui a changé depuis hier</h3>
          <ul className="space-y-1.5 text-xs">
            {(data?.changes ?? []).map((change, i) => (
              <li key={i}>
                {change.event_id ? <Link href={`/events?event=${change.event_id}`} className="hover:text-cyan">{change.text}</Link> : change.text}
              </li>
            ))}
          </ul>
        </section>
      </div>
    </Panel>
  );
}
