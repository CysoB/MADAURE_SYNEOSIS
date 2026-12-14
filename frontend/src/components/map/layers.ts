import { HeatmapLayer } from "@deck.gl/aggregation-layers";
import type { Layer, PickingInfo } from "@deck.gl/core";
import { FillStyleExtension } from "@deck.gl/extensions";
import { ArcLayer, PolygonLayer, ScatterplotLayer } from "@deck.gl/layers";

import type { Schemas } from "@/lib/api";
import { isFresh } from "@/lib/format";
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
}): Layer[] {
  const { features, aggregated, heat, bands = [], arcs, toggles, pulse, selected, onPick, signals = [] } = opts;
  const now = new Date();
  const layers: Layer[] = [];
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
    const zones = features.filter((f) => prop<string>(f, "precision") === "country");
    layers.push(
      new PolygonLayer<MapFeature>({
        id: "imprecise-zones",
        data: zones,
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
            return Array.isArray(fill) ? (fill as [number, number, number, number]) : hexToRgb(category(prop<string>(f, "category")).color, 220);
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
  if (toggles.aircraft) {
    layers.push(
      new ScatterplotLayer<SignalFeature>({
        id: "aircraft",
        data: signals.filter((f) => f.properties.layer === "aircraft"),
        getPosition: (f) => f.geometry.coordinates as [number, number],
        getRadius: 5,
        radiusUnits: "pixels",
        getFillColor: [125, 232, 247, 220],
      }),
    );
  }
  if (toggles.ships) {
    layers.push(
      new ScatterplotLayer<SignalFeature>({
        id: "ships",
        data: signals.filter((f) => f.properties.layer === "ship"),
        getPosition: (f) => f.geometry.coordinates as [number, number],
        getRadius: 5,
        radiusUnits: "pixels",
        getFillColor: [251, 146, 60, 220],
      }),
    );
  }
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
