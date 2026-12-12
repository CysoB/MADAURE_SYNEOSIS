/** Dates are always shown in UTC, with the label explicit, and never merged: the event
 * time, the publication time and the collection time answer different questions. */

const pad = (n: number) => String(n).padStart(2, "0");

export function formatUtc(iso: string | null | undefined, withTime = true): string {
  if (!iso) return "inconnue";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "inconnue";
  const day = `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
  return withTime ? `${day} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())} UTC` : day;
}

export type DateTriple = {
  event_time?: string | null;
  published_at?: string | null;
  collected_at?: string | null;
};

export const DATE_LABELS = {
  event_time: "Événement",
  published_at: "Publication",
  collected_at: "Collecte",
} as const;

export function threeDates(dates: DateTriple): { key: keyof typeof DATE_LABELS; label: string; value: string }[] {
  return (Object.keys(DATE_LABELS) as (keyof typeof DATE_LABELS)[]).map((key) => ({
    key,
    label: DATE_LABELS[key],
    value: formatUtc(dates[key]),
  }));
}

export function ageLabel(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "";
  const minutes = Math.round((now.getTime() - new Date(iso).getTime()) / 60000);
  if (minutes < 1) return "à l'instant";
  if (minutes < 60) return `il y a ${minutes} min`;
  if (minutes < 48 * 60) return `il y a ${Math.round(minutes / 60)} h`;
  return `il y a ${Math.round(minutes / 1440)} j`;
}

export function isFresh(iso: string | null | undefined, now: Date = new Date()): boolean {
  return !!iso && now.getTime() - new Date(iso).getTime() < 3600_000;
}

export const formatNumber = (n: number | null | undefined, digits = 0) =>
  n === null || n === undefined
    ? "—"
    : n.toLocaleString("fr-FR", { maximumFractionDigits: digits });
