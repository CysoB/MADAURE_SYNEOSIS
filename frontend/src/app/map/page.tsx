"use client";

import { useQuery } from "@tanstack/react-query";
import { Layers } from "lucide-react";
import dynamic from "next/dynamic";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";

import { EventList } from "@/components/events/EventList";
import { EventSheet } from "@/components/events/EventSheet";
import { ContextFilters } from "@/components/events/Filters";
import type { LayerToggles } from "@/components/map/layers";
import type { ViewChange } from "@/components/map/OpsMap";
import { Timeline } from "@/components/timeline/Timeline";
import { Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";
import { useAnalystContext } from "@/lib/context";
import { useEvents, useHistogram, useLiveFeed, useMapData } from "@/lib/queries";
import { useUi } from "@/lib/store";

const OpsMap = dynamic(() => import("@/components/map/OpsMap").then((m) => m.OpsMap), { ssr: false });

const LAYER_LABELS: Record<keyof LayerToggles, string> = {
  heatmap: "Densité (heatmap)",
  points: "Événements",
  arcs: "Liens entre événements",
  zones: "Localisations imprécises",
  aircraft: "Avions (OpenSky)",
  ships: "Navires (AIS)",
  ioda: "Connectivité IODA",
  chokepoints: "Détroits (PortWatch)",
};

function MapView() {
  const [ctx, setCtx] = useAnalystContext();
  const [zoom, setZoom] = useState(1.6);
  const [toggles, setToggles] = useState<LayerToggles>({
    heatmap: true,
    points: true,
    arcs: true,
    zones: true,
    aircraft: true,
    ships: true,
    ioda: true,
    chokepoints: true,
  });
  const signals = useQuery({
    queryKey: ["map-signals", zoom],
    queryFn: () => unwrap(api.GET("/map/signals" as never, { params: { query: { zoom } } } as never)) as Promise<{ features: { geometry: { coordinates: number[] }; properties: Record<string, unknown> }[] }>,
    refetchInterval: 60_000,
  });
  const live = useUi((s) => s.live);
  const setLive = useUi((s) => s.setLive);
  useLiveFeed(live);
  // The map shows the whole world for the filters; the list follows the visible area.
  const map = useMapData({ ...ctx, bbox: null }, zoom, false);
  const visible = useEvents(ctx, { limit: 300 });
  const histogram = useHistogram(ctx, "day");

  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const onView = useCallback(
    (view: ViewChange) => {
      setZoom(view.zoom);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => void setCtx({ bbox: view.zoom > 2.2 ? view.bbox : null }), 400);
    },
    [setCtx],
  );
  useEffect(() => () => clearTimeout(timer.current), []);

  const onLive = (on: boolean) => {
    setLive(on);
    if (on) void setCtx({ from: new Date(Date.now() - 24 * 3600_000), to: null });
  };

  return (
    <div className="grid h-full grid-rows-[minmax(0,1fr)_auto] gap-3 p-3">
      <div className="grid h-full min-h-0 grid-cols-1 grid-rows-[minmax(0,1fr)_minmax(0,9rem)] gap-3 lg:grid-cols-[minmax(0,1fr)_380px] lg:grid-rows-1">
        <div className="relative h-full min-h-0 overflow-hidden rounded-[12px] border border-line">
          <OpsMap
            features={map.features.data?.features ?? []}
            aggregated={map.features.data?.aggregated}
            heat={map.heat.data ?? []}
            arcs={map.arcs.data ?? []}
            toggles={toggles}
            selected={ctx.event}
            onPick={(id) => void setCtx({ event: id })}
            onViewChange={onView}
            signals={signals.data?.features ?? []}
          />
          <div className="panel absolute top-2 left-2 z-10 max-h-[calc(100%-0.5rem)] w-52 space-y-1 overflow-y-auto p-2 text-xs">
            <p className="flex items-center gap-1.5 text-muted">
              <Layers className="size-3.5" /> Couches
            </p>
            {(Object.keys(LAYER_LABELS) as (keyof LayerToggles)[]).map((key) => (
              <label key={key} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={Boolean(toggles[key])}
                  onChange={(e) => setToggles((t) => ({ ...t, [key]: e.target.checked }))}
                />
                {LAYER_LABELS[key]}
              </label>
            ))}
            <p className="font-mono text-[10px] text-faint">
              {map.features.data?.total ?? 0} points
              {map.features.data?.aggregated && ` · H3 r${map.features.data.h3_resolution}`}
            </p>
            <p className="font-mono text-[10px] text-faint">
              Signaux · OpenSky / AIS / IODA / PortWatch · {signals.data?.features.length ?? 0} objets
            </p>
          </div>
          <div className="absolute right-3 bottom-2 left-[15.5rem] z-10 max-h-24 overflow-y-auto">
            <div className="panel max-w-[640px] overflow-x-auto px-2 py-1.5">
              <ContextFilters />
            </div>
          </div>
        </div>
        {ctx.event ? (
          <EventSheet id={ctx.event} onClose={() => void setCtx({ event: null })} />
        ) : (
          <Panel title={`Visibles · ${visible.data?.total ?? "…"}`} className="h-full min-h-0">
            <EventList events={visible.data?.items ?? []} selected={ctx.event} onSelect={(id) => void setCtx({ event: id })} />
          </Panel>
        )}
      </div>
      <Timeline
        bins={histogram.data?.bins ?? []}
        from={ctx.from}
        to={ctx.to}
        onWindow={(from, to) => void setCtx({ from, to })}
        dateField={ctx.dateField}
        onDateField={(dateField) => void setCtx({ dateField })}
        live={live}
        onLive={onLive}
      />
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <MapView />
    </Suspense>
  );
}
