"use client";

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { API_BASE, api, unwrap } from "./api";
import { type AnalystContext, eventParams } from "./context";
import { CORPUS_START } from "./corpus";

export function useKpi(days = 7) {
  return useQuery({
    queryKey: ["kpi", days],
    queryFn: () => unwrap(api.GET("/kpi", { params: { query: { days } } })),
    refetchInterval: 60_000,
  });
}

export function useMapData(ctx: AnalystContext, zoom: number, withBbox = true) {
  const query = { ...eventParams(ctx), bbox: withBbox ? (ctx.bbox ?? undefined) : undefined };
  const features = useQuery({
    queryKey: ["map-events", query, Math.round(zoom)],
    queryFn: () => unwrap(api.GET("/map/events", { params: { query: { ...query, zoom } } })),
    placeholderData: keepPreviousData,
  });
  const heat = useQuery({
    queryKey: ["map-heat", query],
    queryFn: () => unwrap(api.GET("/map/heatmap", { params: { query } })),
    placeholderData: keepPreviousData,
  });
  const arcs = useQuery({
    queryKey: ["map-arcs", query],
    queryFn: () => unwrap(api.GET("/map/arcs", { params: { query } })),
    placeholderData: keepPreviousData,
  });
  return { features, heat, arcs };
}

export function useHistogram(ctx: AnalystContext, interval: "hour" | "day" | "week") {
  // The brush background is the whole corpus since September 2026, not the selected window.
  const query = {
    ...eventParams(ctx),
    date_from: CORPUS_START.toISOString(),
    date_to: undefined,
    interval,
  };
  return useQuery({
    queryKey: ["histogram", query],
    queryFn: () => unwrap(api.GET("/timeline/histogram", { params: { query } })),
    placeholderData: keepPreviousData,
  });
}

export function useEvents(ctx: AnalystContext, extra: { q?: string; confirmation?: string[]; source?: string; tone?: string; limit?: number } = {}) {
  const query = {
    ...eventParams(ctx),
    q: extra.q || undefined,
    confirmation_level: extra.confirmation?.length ? extra.confirmation : undefined,
    source_id: extra.source || undefined,
    tone: extra.tone || undefined,
    limit: extra.limit ?? 500,
  };
  return useQuery({
    queryKey: ["events", query],
    queryFn: () => unwrap(api.GET("/events", { params: { query } })),
    placeholderData: keepPreviousData,
  });
}

export function useSources() {
  return useQuery({
    queryKey: ["sources"],
    queryFn: () => unwrap(api.GET("/sources")),
    refetchInterval: 60_000,
  });
}

export type LiveItem = {
  kind: "event" | "document";
  id: string;
  title: string;
  at: string;
  meta: string;
  fresh: boolean; // arrived while the page was open
};
export type LiveState = "connecting" | "live" | "reconnecting";

/** Live feed (SSE): new events and documents; also refreshes the cached views. */
export function useLiveFeed(enabled = true, max = 60) {
  const client = useQueryClient();
  const [items, setItems] = useState<LiveItem[]>([]);
  const [state, setState] = useState<LiveState>("connecting");
  const [lastAt, setLastAt] = useState<string | null>(null);
  useEffect(() => {
    if (!enabled) return;
    const opened = Date.now();
    const since = new Date(Date.now() - 6 * 3600_000).toISOString();
    const source = new EventSource(`${API_BASE}/stream/live?since=${encodeURIComponent(since)}`);
    let invalidate: ReturnType<typeof setTimeout> | undefined;
    const push = (found: Omit<LiveItem, "fresh">) => {
      const item = { ...found, fresh: Date.parse(found.at) > opened };
      setLastAt(new Date().toISOString());
      setItems((list) => [item, ...list.filter((i) => i.id !== item.id)].slice(0, max));
      clearTimeout(invalidate);
      invalidate = setTimeout(() => {
        for (const key of ["kpi", "map-events", "map-heat", "events", "histogram"]) {
          void client.invalidateQueries({ queryKey: [key] });
        }
      }, 2000);
    };
    source.onopen = () => {
      setState("live");
      setLastAt(new Date().toISOString());
    };
    source.onerror = () => setState("reconnecting"); // EventSource retries by itself
    source.addEventListener("event", (e) => {
      const d = JSON.parse((e as MessageEvent).data);
      push({ kind: "event", id: d.id, title: d.title, at: d.updated_at, meta: `${d.category} · ${d.country_code ?? "—"}` });
    });
    source.addEventListener("document", (e) => {
      const d = JSON.parse((e as MessageEvent).data);
      push({ kind: "document", id: d.id, title: d.title, at: d.collected_at, meta: d.source_id });
    });
    return () => {
      clearTimeout(invalidate);
      source.close();
    };
  }, [enabled, max, client]);
  return { items, state, lastAt, connected: state === "live" };
}
