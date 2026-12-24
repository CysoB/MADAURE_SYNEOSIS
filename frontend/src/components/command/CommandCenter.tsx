"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, FileText, MapPin } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useMemo, useState } from "react";

import { DailyBrief } from "@/components/command/DailyBrief";
import { KpiTile } from "@/components/ui/kpi";
import { Badge, Empty, Panel, Tip } from "@/components/ui/primitives";
import { Staggered } from "@/components/ui/Staggered";
import { api, unwrap } from "@/lib/api";
import { ageLabel, formatNumber } from "@/lib/format";
import { useKpi, useLiveFeed, useSources } from "@/lib/queries";
import { ENTITY_TYPES, category } from "@/lib/taxonomy";

const OpsMap = dynamic(() => import("@/components/map/OpsMap").then((m) => m.OpsMap), { ssr: false });

const TOGGLES = { heatmap: true, points: true, arcs: false, zones: false };
const STATUS_TONE = { active: "green", probation: "cyan", degraded: "amber", retired: "muted" } as const;

export function CommandCenter() {
  const [since] = useState(() => new Date(Date.now() - 7 * 24 * 3600_000).toISOString());
  const kpi = useKpi(7);
  const live = useLiveFeed();
  const sources = useSources();
  const map = useQuery({
    queryKey: ["cc-map", since],
    queryFn: () =>
      unwrap(api.GET("/map/events", { params: { query: { date_from: since, date_field: "published", zoom: 1 } } })),
    refetchInterval: 60_000,
  });
  const heat = useQuery({
    queryKey: ["cc-heat", since],
    queryFn: () => unwrap(api.GET("/map/heatmap", { params: { query: { date_from: since, date_field: "published" } } })),
  });
  const unusual = useQuery({
    queryKey: ["unusual"],
    queryFn: () => unwrap(api.GET("/activity/unusual", { params: { query: { hours: 24 } } })),
    refetchInterval: 120_000,
  });
  const top = useQuery({
    queryKey: ["top-entities"],
    queryFn: () => unwrap(api.GET("/entities-top", { params: { query: { days: 7, limit: 12 } } })),
  });
  const alerts = useQuery({
    queryKey: ["cc-alerts"],
    queryFn: () => unwrap(api.GET("/alerts" as never)) as Promise<{ open: number; items: { title: string }[] }>,
    refetchInterval: 15_000,
  });
  const investigations = useQuery({
    queryKey: ["cc-investigations"],
    queryFn: () => unwrap(api.GET("/investigations" as never)) as Promise<{ items: { id: string; question: string; status: string }[] }>,
  });
  const scenarios = useQuery({
    queryKey: ["cc-scenarios"],
    queryFn: () => unwrap(api.GET("/scenarios" as never)) as Promise<{ indicators: unknown[] }[]>,
  });

  const health = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const s of sources.data ?? []) counts[s.status] = (counts[s.status] ?? 0) + 1;
    return counts;
  }, [sources.data]);
  const failing = (sources.data ?? []).filter((s) => s.status === "degraded" || s.consecutive_failures > 0);

  return (
    <div className="flex h-full min-h-0 flex-col gap-3 overflow-y-auto p-3">
      <DailyBrief />
      <Staggered index={0} className="relative z-10 grid shrink-0 grid-cols-2 gap-2 pb-1 sm:grid-cols-3 xl:grid-cols-6">
        <KpiTile compact label="Alertes ouvertes" value={alerts.data?.open ?? null} unit="" definition="Alertes au statut nouveau" />
        <KpiTile compact label="Investigations récentes" value={investigations.data?.items.length ?? null} unit="" definition="Investigations T2 persistées" />
        <KpiTile
          compact
          label="Indicateurs suivis"
          value={scenarios.data ? scenarios.data.reduce((n, s) => n + (s.indicators?.length ?? 0), 0) : null}
          unit=""
          definition="Indicateurs Foresight attachés aux scénarios"
        />
        {(kpi.data?.kpis ?? []).map((k) => (
          <KpiTile
            compact
            key={k.key}
            label={k.label}
            value={k.value ?? null}
            unit={k.unit}
            definition={k.definition}
            digits={k.unit === "%" || k.unit === "heures" ? 1 : 0}
            previous={["documents", "events", "independent_confirmation"].includes(k.key) ? (k.previous ?? null) : undefined}
            series={k.series?.map((p) => ({ day: p.day, value: p.value ?? null }))}
          />
        ))}
      </Staggered>

      <div className="grid min-h-[560px] flex-1 grid-cols-1 gap-3 xl:grid-cols-[minmax(0,1fr)_340px]">
      <div className="relative flex min-h-[280px] flex-col overflow-hidden rounded-[12px] border border-line">
        <p className="shrink-0 px-3 py-1.5 text-xs text-muted">
          7 derniers jours · <span className="font-mono text-cyan">{map.data?.total ?? "—"}</span> événements
        </p>
        <div className="relative min-h-0 flex-1">
        <OpsMap
          features={map.data?.features ?? []}
          aggregated={map.data?.aggregated}
          heat={heat.data ?? []}
          toggles={TOGGLES}
          autoRotate
          initialZoom={1.4}
        />
        <div className="absolute right-3 bottom-12 left-3 z-10 flex max-w-[calc(100%-1.5rem)] flex-wrap gap-2 text-[11px]">
          {(unusual.data ?? []).filter((z) => z.status === "unusual").slice(0, 4).map((z) => (
            <Link key={z.country_code} href={`/map?country=${z.country_code}`} className="panel border-amber/40 px-2 py-1 text-amber">
              <AlertTriangle className="mr-1 inline size-3" />
              {z.country_code} · surprise {formatNumber(z.surprise * 100, 1)} %
            </Link>
          ))}
        </div>
        </div>
      </div>

      <div className="min-h-[240px] space-y-3 overflow-y-auto xl:min-h-0">
        <Staggered index={2} className="h-64 shrink-0">
          <Panel title="Fil live" live={live.connected} className="h-full">
            <ul className="h-52 space-y-px overflow-y-auto p-1.5">
              {live.items.length === 0 && <Empty>En attente de nouveaux éléments…</Empty>}
              {live.items.map((item) => (
                <li key={`${item.kind}-${item.id}`}>
                  <Link
                    href={item.kind === "event" ? `/events?event=${item.id}` : "/events"}
                    className="flex gap-2 rounded-md px-1.5 py-1 hover:bg-raised"
                  >
                    {item.kind === "event" ? (
                      <MapPin className="mt-0.5 size-3.5 shrink-0 text-cyan" />
                    ) : (
                      <FileText className="mt-0.5 size-3.5 shrink-0 text-faint" />
                    )}
                    <span className="min-w-0">
                      <span className="line-clamp-2 text-xs">{item.title}</span>
                      <span className="font-mono text-[10px] text-faint">
                        {item.meta} · {ageLabel(item.at)}
                      </span>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </Panel>
        </Staggered>
        <Staggered index={3}>
          <Panel title="Activité inhabituelle (24 h)">
            <ul className="max-h-36 overflow-y-auto p-1.5 text-xs">
              {(unusual.data ?? []).length === 0 && <Empty>Aucune zone au-dessus du taux de base.</Empty>}
              {(unusual.data ?? []).map((z) => (
                <li key={z.country_code} className="grid grid-cols-[2.5rem_minmax(0,1fr)] items-start gap-x-2 gap-y-1 px-1.5 py-1">
                  <span className="font-mono text-amber">{z.country_code}</span>
                  <span className="min-w-0 text-muted">
                    {z.count} évén. · attendu {formatNumber(z.expected, 1)}
                  </span>
                  {z.status === "insufficient_history" ? (
                    <Tip content={`${formatNumber(z.history_days, 1)} j d'historique : 7 j requis`}>
                      <Badge className="col-start-2 max-w-full whitespace-normal">historique insuffisant</Badge>
                    </Tip>
                  ) : (
                    <Badge tone="amber" className="col-start-2 max-w-full">p = {z.p_value.toExponential(1)}</Badge>
                  )}
                </li>
              ))}
            </ul>
          </Panel>
        </Staggered>
        <Staggered index={4}>
          <Panel title="Entités les plus citées (7 j)">
            <div className="flex max-h-32 flex-wrap gap-1.5 overflow-y-auto p-2.5">
              {(top.data ?? []).length === 0 && <Empty>Pas encore d&apos;entités.</Empty>}
              {(top.data ?? []).map((e) => (
                <Link
                  key={e.id}
                  href={`/graph?entity=${e.id}`}
                  className="inline-flex items-center gap-1.5 rounded-md border border-line px-2 py-0.5 text-xs hover:border-line-strong"
                >
                  <span className="size-1.5 rounded-full" style={{ background: ENTITY_TYPES[e.type]?.color ?? category(null).color }} />
                  {e.name}
                  <span className="font-mono text-[10px] text-faint">{e.mentions}</span>
                </Link>
              ))}
            </div>
          </Panel>
        </Staggered>
        <Staggered index={5}>
          <Panel title="Santé des sources" actions={<Link href="/sources" className="text-[11px] text-cyan">détail</Link>}>
            <div className="space-y-2 p-2.5">
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(health).map(([status, n]) => (
                  <Badge key={status} tone={STATUS_TONE[status as keyof typeof STATUS_TONE] ?? "muted"}>
                    {status} {n}
                  </Badge>
                ))}
              </div>
              {failing.slice(0, 4).map((s) => (
                <p key={s.id} className="truncate text-[11px] text-amber" title={s.last_error ?? ""}>
                  {s.name} — {s.fallback_active ? "repli actif" : `${s.consecutive_failures} échec(s)`}
                </p>
              ))}
            </div>
          </Panel>
        </Staggered>
      </div>
      </div>
    </div>
  );
}
