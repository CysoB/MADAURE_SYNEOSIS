"use client";

import "maplibre-gl/dist/maplibre-gl.css";

import { MapboxOverlay } from "@deck.gl/mapbox";
import maplibregl, { type Map as MapLibreMap } from "maplibre-gl";
import { useReducedMotion } from "motion/react";
import { useEffect, useRef, useState } from "react";

import type { Schemas } from "@/lib/api";

import { runFrames } from "@/lib/frames";

import { basemapFromEnv } from "./basemap";
import { type AnomalyZone, type HeatBand, type LayerToggles, type MapArc, type MapFeature, type SignalFeature, type SignalHover, type SignalTrack, buildLayers } from "./layers";

export type ViewChange = { bbox: string; zoom: number };

type Props = {
  features: MapFeature[];
  aggregated?: boolean;
  heat?: Schemas["HeatPoint"][];
  bands?: HeatBand[];
  arcs?: MapArc[];
  toggles: LayerToggles;
  autoRotate?: boolean;
  initialZoom?: number;
  interactive?: boolean;
  selected?: string | null;
  onPick?: (id: string) => void;
  onViewChange?: (view: ViewChange) => void;
  signals?: SignalFeature[];
  tracks?: SignalTrack[];
  anomalies?: AnomalyZone[];
};

const NO_ZONE: AnomalyZone[] = [];


function bboxOf(map: MapLibreMap): string {
  const b = map.getBounds();
  const clamp = (v: number, lim: number) => Math.max(-lim, Math.min(lim, v));
  return [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]
    .map((v, i) => clamp(v, i % 2 ? 90 : 180).toFixed(3))
    .join(",");
}

export function OpsMap({
  features,
  aggregated = false,
  heat = [],
  bands = [],
  arcs = [],
  toggles,
  autoRotate = false,
  initialZoom = 1.6,
  interactive = true,
  selected,
  onPick,
  onViewChange,
  signals = [],
  tracks = [],
  anomalies = NO_ZONE,
}: Props) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const overlay = useRef<MapboxOverlay | null>(null);
  const viewCallback = useRef(onViewChange);
  const pickCallback = useRef(onPick);
  const [ready, setReady] = useState(false);
  const [pulse, setPulse] = useState(0);
  const [signalHover, setSignalHover] = useState<SignalHover>(null);
  const reduced = useReducedMotion();

  useEffect(() => {
    viewCallback.current = onViewChange;
    pickCallback.current = onPick;
  }, [onViewChange, onPick]);

  useEffect(() => {
    if (!container.current) return;
    const basemap = basemapFromEnv();
    let disposed = false;
    let map: MapLibreMap | null = null;
    (async () => {
      await basemap.prepare?.();
      if (disposed || !container.current) return;
      map = new maplibregl.Map({
        container: container.current,
        style: basemap.style,
        center: [12, 28],
        zoom: initialZoom,
        attributionControl: { compact: true },
        interactive,
        renderWorldCopies: false,
      });
      mapRef.current = map;
      const deck = new MapboxOverlay({ interleaved: true, layers: [] });
      overlay.current = deck;
      map.addControl(deck as unknown as maplibregl.IControl);
      if (interactive) map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
      map.on("style.load", () => {
        if (!map) return;
        basemap.restyle(map);
        // MapLibre's "globe" preset turns into Mercator by itself when zooming in; deck.gl's
        // interleaved overlay only supports the "globe" and "mercator" presets.
        map.setProjection({ type: "globe" });
        map.setSky({
          "sky-color": "#05070D",
          "horizon-color": "#0B2A3A",
          "fog-color": "#05070D",
          "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 0.9, 4, 0.6, 6, 0],
        });
        setReady(true);
      });
      map.on("moveend", () => {
        if (map) viewCallback.current?.({ bbox: bboxOf(map), zoom: map.getZoom() });
      });
      map.on("click", (event) => {
        const picked = overlay.current?.pickObject({
          x: event.point.x,
          y: event.point.y,
          radius: 8,
        });
        const object = picked?.object as { source_id?: string; properties?: { id?: string } } | undefined;
        const id = object?.source_id || object?.properties?.id;
        if (id) pickCallback.current?.(id);
      });
    })();
    return () => {
      disposed = true;
      overlay.current = null;
      mapRef.current = null;
      map?.remove();
    };
  }, [initialZoom, interactive]);

  // The globe is created before the flex layout settles. Without resize(), it stays
  // pinned to a corner of a container that later grows. A CSS transform on an
  // ancestor (entrance animation) has the same effect, so the map sits in a plain div.
  useEffect(() => {
    const el = container.current;
    const map = mapRef.current;
    if (!ready || !el || !map) return;
    const observer = new ResizeObserver(() => map.resize());
    observer.observe(el);
    map.resize();
    return () => observer.disconnect();
  }, [ready]);

  // Slow rotation of the globe (Command Center), paused while the user interacts.
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map || !autoRotate || reduced) return;
    let paused = false;
    const pause = () => (paused = true);
    const resume = () => (paused = false);
    map.on("mousedown", pause);
    map.on("mouseup", resume);
    const stop = runFrames(() => {
      if (paused || map.getZoom() >= 3) return;
      const c = map.getCenter();
      map.setCenter([((c.lng + 180.06) % 360) - 180, c.lat]);
    });
    return () => {
      stop();
      map.off("mousedown", pause);
      map.off("mouseup", resume);
    };
  }, [ready, autoRotate, reduced]);

  // One clock for the pulse of events under an hour, the breathing zones and the trails.
  const moving = tracks.length > 0 || anomalies.length > 0 || toggles.chokepoints;
  useEffect(() => {
    const now = Date.now();
    const hasFresh = features.some((f) => now - Date.parse(String(f.properties.created_at)) < 3600_000);
    if ((!hasFresh && !moving) || reduced) return;
    const start = performance.now();
    return runFrames((t) => setPulse(((t - start) / 2400) % 1), 30);
  }, [features, moving, reduced]);

  useEffect(() => {
    overlay.current?.setProps({
      layers: buildLayers({
        features,
        aggregated,
        heat,
        bands,
        arcs,
        toggles,
        pulse,
        selected,
        onPick,
        signals,
        tracks,
        onSignalHover: setSignalHover,
        anomalies,
      }),
    });
  }, [features, aggregated, heat, bands, arcs, toggles, pulse, selected, onPick, signals, tracks, anomalies, ready]);

  // MapLibre sets `position: relative` on its container: size it from a positioned wrapper.
  return (
    <div className="absolute inset-0" aria-label="Carte des événements" role="region">
      <div ref={container} className="h-full w-full" />
      {signalHover && (
        <div
          className="pointer-events-none absolute z-20 max-w-56 rounded-md border border-line bg-surface-solid px-2 py-1 text-[11px] shadow-lg"
          style={{ left: signalHover.x + 12, top: signalHover.y + 12 }}
        >
          <p className="font-medium text-fg">{signalHover.title}</p>
          <p className="text-muted">{signalHover.detail}</p>
        </div>
      )}
    </div>
  );
}
