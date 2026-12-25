import { HeatmapLayer } from "@deck.gl/aggregation-layers";
import type { Layer, PickingInfo } from "@deck.gl/core";
import { FillStyleExtension } from "@deck.gl/extensions";
import { TripsLayer } from "@deck.gl/geo-layers";
import { ArcLayer, IconLayer, PolygonLayer, ScatterplotLayer } from "@deck.gl/layers";

import type { Schemas } from "@/lib/api";
import { isFresh } from "@/lib/format";
import { freshness } from "@/lib/frames";
import { category, hexToRgb } from "@/lib/taxonomy";

export type MapFeature = {
  geometry: { coordinates: number[] };
  properties: Record<string, unknown>;
};
export type MapArc = {
  source: number[];
  target: number[];
  weight: number;
  source_id?: string;
  target_id?: string;
};
export type LayerToggles = {
  heatmap: boolean;
  points: boolean;
  arcs: boolean;
  zones: boolean;
  aircraft?: boolean;
  ships?: boolean;
  ioda?: boolean;
  chokepoints?: boolean;
};
export type SignalFeature = {
  geometry: { coordinates: number[] };
  properties: Record<string, unknown>;
};
export type SignalTrack = {
  id: string;
  layer: string;
  path: [number, number][];
  times: number[]; // when each position was observed, in seconds
  level: string;
  reason: string;
  label: string;
  flight_type?: string;
  summary?: string;
};
/** Country whose activity is above its usual rate. */
export type AnomalyZone = { country_code: string; lat: number | null; lon: number | null };
export type SignalHover = { x: number; y: number; title: string; detail: string } | null;

const CRITICAL_COLOR: [number, number, number] = [244, 63, 94];
const ATTENTION_COLOR: [number, number, number] = [251, 191, 36];
const COMMERCIAL_COLOR: [number, number, number] = [125, 232, 247];
const GENERAL_COLOR: [number, number, number] = [74, 222, 128];
const STATE_COLOR: [number, number, number] = [167, 139, 250];

const PLANE_ICON = { url: "/icons/aircraft.svg", width: 64, height: 64, mask: true };
const SHIP_ICON = { url: "/icons/vessel.svg", width: 64, height: 64, mask: true };

export function trackColor(_id: string, level: string, flightType = ""): [number, number, number] {
  if (level === "critical" || flightType === "emergency") return CRITICAL_COLOR;
  if (flightType === "state") return STATE_COLOR;
  if (flightType === "unknown") return ATTENTION_COLOR;
  if (flightType === "general") return GENERAL_COLOR;
  return COMMERCIAL_COLOR;
}

/** Last few positions, stopping at a jump that is no longer the same flight leg. */
function recentTrail<T extends { path: [number, number][]; times: number[] }>(track: T): T {
  const { path, times } = track;
  let start = path.length - 1;
  // A line is drawn between two positions only when the craft could have flown or sailed it.
  while (start > 0 && times[start] - times[start - 1] <= 1800 && distanceKm(path[start], path[start - 1]) <= 500) start--;
  return { ...track, path: path.slice(start), times: times.slice(start) };
}

function distanceKm(a: [number, number], b: [number, number]): number {
  const dLat = (b[1] - a[1]) * 111.32;
  const dLon = (b[0] - a[0]) * 111.32 * Math.max(Math.cos((a[1] * Math.PI) / 180), 0.2);
  return Math.hypot(dLat, dLon);
}

function craftHeading(feature: SignalFeature): number {
  const value = Number(feature.properties.heading);
  return Number.isFinite(value) ? value : 0;
}

function craftSize(level: string): number {
  if (level === "critical") return 34;
  if (level === "attention") return 30;
  return 24;
}
export type HeatBand = {
  id: string;
  points: { lat: number; lon: number; weight: number }[];
  colorRange: [number, number, number, number][];
};

const CONFIRMATION_RADIUS: Record<string, number> = {
  single_source: 4,
  corroborated: 6.5,
  widely_reported: 9,
};

const prop = <T,>(f: MapFeature, key: string) => f.properties[key] as T;
const propSignal = (f: SignalFeature, key: string) => String(f.properties[key] ?? "");

function levelLabel(level: string): string {
  if (level === "critical") return "Critique";
  if (level === "attention") return "À suivre";
  return "Routine";
}


/** Diagonal hatch pattern (mask) for imprecise, country-level locations. */
function hatchAtlas(): HTMLCanvasElement | undefined {
  if (typeof document === "undefined") return undefined;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 16;
  const ctx = canvas.getContext("2d");
  if (!ctx) return undefined;
  ctx.strokeStyle = "#fff";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(0, 16);
  ctx.lineTo(16, 0);
  ctx.stroke();
  return canvas;
}

let atlas: HTMLCanvasElement | undefined;

function circle([lon, lat]: [number, number], km: number, steps = 48): [number, number][] {
  const dLat = km / 111.32;
  const dLon = km / (111.32 * Math.max(Math.cos((lat * Math.PI) / 180), 0.2));
  return Array.from({ length: steps + 1 }, (_, i) => {
    const a = (i / steps) * 2 * Math.PI;
    return [lon + dLon * Math.cos(a), lat + dLat * Math.sin(a)];
  });
}

export function buildLayers(opts: {
  features: MapFeature[];
  aggregated: boolean;
  heat: Schemas["HeatPoint"][];
  bands?: HeatBand[];
  arcs: MapArc[];
  toggles: LayerToggles;
  pulse: number;
  selected?: string | null;
  onPick?: (id: string) => void;
  signals?: SignalFeature[];
  tracks?: SignalTrack[];
  onSignalHover?: (hover: SignalHover) => void;
  anomalies?: AnomalyZone[];
}): Layer[] {
  const { features, aggregated, heat, bands = [], arcs, toggles, pulse, selected, onPick, signals = [], tracks = [], onSignalHover, anomalies = [] } = opts;
  const now = new Date();
  const layers: Layer[] = [];
  const zones = anomalies.filter((z) => z.lat !== null && z.lon !== null);
  if (zones.length) {
    const breath = (1 - Math.cos(pulse * 2 * Math.PI)) / 2;
    layers.push(
      new ScatterplotLayer<AnomalyZone>({
        id: "anomaly-zones",
        data: zones,
        getPosition: (z) => [z.lon as number, z.lat as number],
        getRadius: 420_000,
        radiusMinPixels: 14,
        radiusMaxPixels: 90,
        getFillColor: [245, 158, 11, Math.round(28 + 42 * breath)],
        getLineColor: [245, 158, 11, Math.round(110 + 110 * breath)],
        stroked: true,
        lineWidthMinPixels: 1.5,
        updateTriggers: { getFillColor: pulse, getLineColor: pulse },
      }),
    );
  }
  if (toggles.heatmap && heat.length) {
    layers.push(
      new HeatmapLayer<Schemas["HeatPoint"]>({
        id: "heatmap",
        data: heat,
        getPosition: (d) => [d.lon, d.lat],
        getWeight: (d) => d.weight,
        radiusPixels: 42,
        intensity: 1.1,
        threshold: 0.04,
        colorRange: [
          [139, 92, 246, 0],
          [139, 92, 246, 90],
          [124, 108, 246, 150],
          [34, 211, 238, 190],
          [125, 232, 247, 225],
          [255, 255, 255, 255],
        ],
      }),
    );
  }
  if (toggles.heatmap) {
    for (const band of bands) {
      if (!band.points.length) continue;
      layers.push(
        new HeatmapLayer<{ lat: number; lon: number; weight: number }>({
          id: `heat-${band.id}`,
          data: band.points,
          getPosition: (d) => [d.lon, d.lat],
          getWeight: (d) => d.weight,
          radiusPixels: 70,
          intensity: 1.3,
          threshold: 0.05,
          colorRange: band.colorRange,
        }),
      );
    }
  }
  if (toggles.zones && !aggregated) {
    atlas ??= hatchAtlas();
    const imprecise = features.filter((f) => prop<string>(f, "precision") === "country");
    layers.push(
      new PolygonLayer<MapFeature>({
        id: "imprecise-zones",
        data: imprecise,
        getPolygon: (f) => circle(f.geometry.coordinates as [number, number], 260),
        getFillColor: (f) => hexToRgb(category(prop<string>(f, "category")).color, 70),
        getLineColor: [34, 211, 238, 90],
        lineWidthMinPixels: 1,
        stroked: true,
        filled: true,
        fillPatternAtlas: atlas,
        fillPatternMapping: { hatch: { x: 0, y: 0, width: 16, height: 16, mask: true } },
        getFillPattern: () => "hatch",
        getFillPatternScale: 0.6,
        extensions: [new FillStyleExtension({ pattern: true })],
        pickable: true,
        onClick: (info: PickingInfo<MapFeature>) => {
          const id = info.object && prop<string>(info.object, "id");
          if (id && onPick) onPick(id);
        },
      } as ConstructorParameters<typeof PolygonLayer<MapFeature>>[0]),
    );
  }
  if (toggles.arcs && arcs.length) {
    layers.push(
      new ArcLayer<MapArc>({
        id: "related-arcs",
        data: arcs,
        getSourcePosition: (d) => d.source as [number, number],
        getTargetPosition: (d) => d.target as [number, number],
        getSourceColor: [34, 211, 238, 170],
        getTargetColor: [139, 92, 246, 170],
        getWidth: (d) => 1 + d.weight * 2,
        greatCircle: true,
        pickable: true,
        onClick: (info: PickingInfo<MapArc>) => {
          const id = info.object?.source_id;
          if (id && onPick) onPick(id);
        },
      }),
    );
  }
  if (toggles.points) {
    if (aggregated) {
      layers.push(
        new ScatterplotLayer<MapFeature>({
          id: "cells",
          data: features,
          getPosition: (f) => f.geometry.coordinates as [number, number],
          getRadius: (f) => 4 + Math.sqrt(prop<number>(f, "count")) * 2.2,
          radiusUnits: "pixels",
          getFillColor: (f) => hexToRgb(category(prop<string>(f, "category")).color, 150),
          getLineColor: [230, 237, 247, 120],
          stroked: true,
          lineWidthMinPixels: 1,
        }),
      );
    } else {
      const fresh = features.filter((f) => isFresh(prop<string>(f, "created_at"), now));
      if (fresh.length) {
        layers.push(
          new ScatterplotLayer<MapFeature>({
            id: "live-pulse",
            data: fresh,
            getPosition: (f) => f.geometry.coordinates as [number, number],
            getRadius: () => 8 + pulse * 14,
            radiusUnits: "pixels",
            filled: false,
            stroked: true,
            getLineColor: [16, 185, 129, Math.round(220 * (1 - pulse))],
            lineWidthMinPixels: 1.5,
            updateTriggers: { getRadius: pulse, getLineColor: pulse },
          }),
        );
      }
      layers.push(
        new ScatterplotLayer<MapFeature>({
          id: "events",
          data: features,
          pickable: true,
          getPosition: (f) => f.geometry.coordinates as [number, number],
          getRadius: (f) => prop<number>(f, "radius") || (CONFIRMATION_RADIUS[prop<string>(f, "confirmation_level")] ?? 4),
          radiusUnits: "pixels",
          getFillColor: (f) => {
            const fill = prop<number[]>(f, "fill");
            if (Array.isArray(fill)) return fill as [number, number, number, number];
            // A recent event is opaque; it fades over 24 hours.
            return hexToRgb(category(prop<string>(f, "category")).color, Math.round(235 * freshness(prop<string>(f, "created_at"), now.getTime())));
          },
          getLineColor: (f) =>
            prop<string>(f, "id") === selected ? [255, 255, 255, 255] : [5, 7, 13, 200],
          lineWidthMinPixels: 1,
          stroked: true,
          onClick: (info: PickingInfo<MapFeature>) => {
            const id = info.object && prop<string>(info.object, "id");
            if (id && onPick) onPick(id);
          },
          updateTriggers: { getLineColor: selected },
        }),
      );
    }
  }
  const craftLayers = (id: string, layerName: string) => {
    const points = signals.filter((f) => f.properties.layer === layerName);
    const trails = tracks
      .filter((t) => t.layer === layerName && t.path.length >= 2)
      .map(recentTrail)
      .filter((t) => t.path.length >= 2);
    if (trails.length) {
      layers.push(
        new TripsLayer<SignalTrack>({
          id: `${id}-tracks`,
          data: trails,
          getPath: (d) => d.path,
          // Observed times, on the scale of each trail (0 = first position, 1 = last).
          getTimestamps: (d) => d.times.map((t) => (t - d.times[0]) / Math.max(1, d.times[d.times.length - 1] - d.times[0])),
          currentTime: pulse || 1,
          trailLength: pulse ? 0.9 : 2,
          fadeTrail: true,
          getColor: (d) => [...trackColor(d.id, d.level, d.flight_type), 150],
          getWidth: 1.6,
          widthUnits: "pixels",
          jointRounded: true,
          capRounded: true,
        }),
      );
    }
    if (!points.length) return;
    layers.push(
      new IconLayer<SignalFeature>({
        id,
        data: points,
        pickable: true,
        billboard: true,
        getIcon: () => (layerName === "ship" ? SHIP_ICON : PLANE_ICON),
        getPosition: (f) => f.geometry.coordinates as [number, number],
        getAngle: craftHeading,
        getSize: (f) => craftSize(propSignal(f, "level")),
        sizeUnits: "pixels",
        getColor: (f) => [
          ...trackColor(propSignal(f, "ident") || propSignal(f, "label") || id, propSignal(f, "level"), propSignal(f, "flight_type")),
          245,
        ],
        onHover: (info: PickingInfo<SignalFeature>) => {
          const item = info.object;
          if (!item || !onSignalHover) {
            onSignalHover?.(null);
            return;
          }
          const summary = propSignal(item, "summary");
          onSignalHover({
            x: info.x,
            y: info.y,
            title: propSignal(item, "label") || propSignal(item, "ident"),
            detail: summary || `${levelLabel(propSignal(item, "level"))} · ${propSignal(item, "reason")}`,
          });
        },
      }),
    );
  };
  if (toggles.aircraft) craftLayers("aircraft", "aircraft");
  if (toggles.ships) craftLayers("ships", "ship");
  if (toggles.ioda) {
    layers.push(
      new ScatterplotLayer<SignalFeature>({
        id: "ioda",
        data: signals.filter((f) => f.properties.layer === "ioda"),
        getPosition: (f) => f.geometry.coordinates as [number, number],
        getRadius: 18,
        radiusUnits: "pixels",
        getFillColor: [139, 92, 246, 90],
        stroked: true,
        getLineColor: [139, 92, 246, 200],
      }),
    );
  }
  if (toggles.chokepoints) {
    layers.push(
      new ScatterplotLayer<SignalFeature>({
        id: "chokepoints",
        data: signals.filter((f) => f.properties.layer === "chokepoint"),
        getPosition: (f) => f.geometry.coordinates as [number, number],
        getRadius: () => 10 + pulse * 10,
        radiusUnits: "pixels",
        filled: false,
        stroked: true,
        getLineColor: [244, 63, 94, 220],
        lineWidthMinPixels: 2,
        updateTriggers: { getRadius: pulse },
      }),
    );
  }
  return layers;
}
