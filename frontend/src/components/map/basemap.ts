import type { Map as MapLibreMap, StyleSpecification } from "maplibre-gl";

/** A basemap: where the style comes from, and how it is restyled to the house palette. */
export interface BasemapProvider {
  id: string;
  style: string | StyleSpecification;
  /** Called once the style is loaded (protocol registration, paint overrides). */
  restyle(map: MapLibreMap): void;
  prepare?(): Promise<void>;
}

const PALETTE = {
  land: "#070B14",
  water: "#0A1628",
  border: "rgba(34, 211, 238, 0.35)",
  road: "#0E1626",
  building: "#0B1220",
  label: "#6B7C96",
  halo: "#05070D",
};

function safely(action: () => void) {
  try {
    action();
  } catch {
    // Layers differ between styles: a missing property is not an error.
  }
}

/** Client-side restyle of a vector style: land, water, glowing borders, muted roads and
 * buildings, small blue-grey labels. Attribution is left untouched. */
export function restyleDark(map: MapLibreMap) {
  for (const layer of map.getStyle().layers ?? []) {
    const id = layer.id.toLowerCase();
    const set = (prop: string, value: unknown) =>
      safely(() => map.setPaintProperty(layer.id, prop, value));
    if (layer.type === "background") set("background-color", PALETTE.land);
    else if (layer.type === "fill" && /water|ocean|sea|lake/.test(id)) set("fill-color", PALETTE.water);
    else if (layer.type === "fill" && /building/.test(id)) {
      set("fill-color", PALETTE.building);
      set("fill-opacity", 0.35);
    } else if (layer.type === "fill") {
      set("fill-color", PALETTE.land);
      set("fill-opacity", 0.55);
    } else if (layer.type === "fill-extrusion") {
      set("fill-extrusion-color", PALETTE.building);
      set("fill-extrusion-opacity", 0.3);
    } else if (layer.type === "line" && /boundary|admin|border/.test(id)) {
      set("line-color", PALETTE.border);
      set("line-blur", 0.8);
    } else if (layer.type === "line" && /water|river/.test(id)) {
      set("line-color", PALETTE.water);
    } else if (layer.type === "line") {
      set("line-color", PALETTE.road);
      set("line-opacity", 0.45);
    } else if (layer.type === "symbol") {
      set("text-color", PALETTE.label);
      set("text-halo-color", PALETTE.halo);
      set("text-halo-width", 1);
      set("icon-opacity", 0.35);
      // Only constant sizes are scaled: zoom expressions must stay top-level.
      const size = map.getLayoutProperty(layer.id, "text-size");
      if (typeof size === "number") safely(() => map.setLayoutProperty(layer.id, "text-size", size * 0.85));
    }
  }
}

/** OpenFreeMap "dark" style: free, no key, no quota. */
export const openFreeMapDark: BasemapProvider = {
  id: "openfreemap-dark",
  style: "https://tiles.openfreemap.org/styles/dark",
  restyle: restyleDark,
};

/** Offline option: self-hosted Protomaps PMTiles ("black" flavor) behind the same
 * interface. NEXT_PUBLIC_PMTILES_STYLE_URL points to a style whose sources use pmtiles://. */
export function protomapsBlack(styleUrl: string): BasemapProvider {
  return {
    id: "protomaps-black",
    style: styleUrl,
    restyle: restyleDark,
    async prepare() {
      const [{ Protocol }, maplibre] = await Promise.all([import("pmtiles"), import("maplibre-gl")]);
      const protocol = new Protocol();
      maplibre.addProtocol("pmtiles", protocol.tile);
    },
  };
}

export function basemapFromEnv(): BasemapProvider {
  const pmtiles = process.env.NEXT_PUBLIC_PMTILES_STYLE_URL;
  return pmtiles ? protomapsBlack(pmtiles) : openFreeMapDark;
}
