"use client";

import "maplibre-gl/dist/maplibre-gl.css";

import { MapboxOverlay } from "@deck.gl/mapbox";
import maplibregl, { type Map as MapLibreMap } from "maplibre-gl";
import { useReducedMotion } from "motion/react";
import { useEffect, useRef, useState } from "react";

import type { Schemas } from "@/lib/api";

import { basemapFromEnv } from "./basemap";
import { type LayerToggles, type MapArc, type MapFeature, type SignalFeature, buildLayers } from "./layers";

export type ViewChange = { bbox: string; zoom: number };

type Props = {
  features: MapFeature[];
  aggregated?: boolean;
  heat?: Schemas["HeatPoint"][];
  arcs?: MapArc[];
  toggles: LayerToggles;
  autoRotate?: boolean;
  initialZoom?: number;
  interactive?: boolean;
  selected?: string | null;
  onPick?: (id: string) => void;
  onViewChange?: (view: ViewChange) => void;
  signals?: SignalFeature[];
};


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
  arcs = [],
  toggles,
  autoRotate = false,
  initialZoom = 1.6,
  interactive = true,
  selected,
  onPick,
  onViewChange,
  signals = [],
}: Props) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const overlay = useRef<MapboxOverlay | null>(null);
  const viewCallback = useRef(onViewChange);
  const [ready, setReady] = useState(false);
  const [pulse, setPulse] = useState(0);
  const reduced = useReducedMotion();

  useEffect(() => {
    viewCallback.current = onViewChange;
  }, [onViewChange]);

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
    })();
    return () => {
      disposed = true;
      overlay.current = null;
      mapRef.current = null;
      map?.remove();
    };
  }, [initialZoom, interactive]);

  // Slow rotation of the globe (Command Center), paused while the user interacts.
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map || !autoRotate || reduced) return;
    let frame = 0;
    let paused = false;
    const pause = () => (paused = true);
    const resume = () => (paused = false);
    map.on("mousedown", pause);
    map.on("mouseup", resume);
    const tick = () => {
      if (!paused && map.getZoom() < 3) {
        const c = map.getCenter();
        map.setCenter([((c.lng + 180.06) % 360) - 180, c.lat]);
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      map.off("mousedown", pause);
      map.off("mouseup", resume);
    };
  }, [ready, autoRotate, reduced]);

  // Pulse of events reported less than an hour ago.
  useEffect(() => {
    const now = Date.now();
    const hasFresh = features.some((f) => now - Date.parse(String(f.properties.created_at)) < 3600_000);
    if (!hasFresh || reduced) return;
    let frame = 0;
    const start = performance.now();
    const tick = (t: number) => {
      setPulse(((t - start) / 1600) % 1);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [features, reduced]);

  useEffect(() => {
    overlay.current?.setProps({
      layers: buildLayers({ features, aggregated, heat, arcs, toggles, pulse, selected, onPick, signals }),
    });
  }, [features, aggregated, heat, arcs, toggles, pulse, selected, onPick, signals, ready]);

  // MapLibre sets `position: relative` on its container: size it from a positioned wrapper.
  return (
    <div className="absolute inset-0" aria-label="Carte des événements" role="region">
      <div ref={container} className="h-full w-full" />
    </div>
  );
}
