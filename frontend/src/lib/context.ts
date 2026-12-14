"use client";

import {
  parseAsArrayOf,
  parseAsIsoDateTime,
  parseAsString,
  parseAsStringLiteral,
  useQueryStates,
} from "nuqs";

/** Shared analyst context: lives in the URL, drives every view (one view = one link). */
export const contextParsers = {
  bbox: parseAsString,
  country: parseAsArrayOf(parseAsString).withDefault([]),
  cat: parseAsArrayOf(parseAsString).withDefault([]),
  from: parseAsIsoDateTime,
  to: parseAsIsoDateTime,
  dateField: parseAsStringLiteral(["event", "published"] as const).withDefault("event"),
  entity: parseAsString,
  event: parseAsString,
  id: parseAsString,
};

export function useAnalystContext() {
  return useQueryStates(contextParsers, { history: "replace" });
}

export type AnalystContext = ReturnType<typeof useAnalystContext>[0];

/** Query parameters understood by /events, /map/* and /timeline/histogram. */
export function eventParams(ctx: AnalystContext) {
  return {
    bbox: ctx.bbox ?? undefined,
    country: ctx.country.length ? ctx.country : undefined,
    category: ctx.cat.length ? ctx.cat : undefined,
    date_from: ctx.from?.toISOString(),
    date_to: ctx.to?.toISOString(),
    date_field: ctx.dateField,
  };
}
