"use client";

import { useState } from "react";

import { formatNumber, formatUtc } from "@/lib/format";
import { CHART_INK } from "@/lib/taxonomy";

export type Zone = "escalation" | "trend" | "deescalation";
export const ZONES: Record<Zone, { label: string; color: string }> = {
  escalation: { label: "Escalade", color: "#F43F5E" },
  trend: { label: "Poursuite", color: "#D97706" },
  deescalation: { label: "Désescalade", color: "#10B981" },
};

/** Zone of each count, with the same rule as the server (`kind_shares`). */
export function zonesOf(pmf: number[], threshold: number): Zone[] {
  const total = pmf.reduce((a, b) => a + b, 0) || 1;
  let sum = 0;
  let quartile = pmf.length - 1;
  for (let i = 0; i < pmf.length; i++) {
    sum += pmf[i] / total;
    if (sum >= 0.25) {
      quartile = i;
      break;
    }
  }
  const quiet = threshold > 0 ? Math.min(quartile, threshold - 1) : -1;
  return pmf.map((_, n) => (n >= threshold ? "escalation" : n <= quiet ? "deescalation" : "trend"));
}

const W = 640;
const H = 230;
const LEFT = 78;
const EDGE = 330;
const TOP = 14;
const BOTTOM = 30;

/** Fan: from the issue date to the distribution of the count at the deadline. Only the
 * deadline is forecast: the wedges join two dates, they are not trajectories. */
export function FanChart({ pmf, threshold, shares, issuedAt, resolvesAt, low, high }: {
  pmf: number[];
  threshold: number;
  shares: Partial<Record<Zone, number>>;
  issuedAt: string;
  resolvesAt: string;
  low: number | null;
  high: number | null;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const zones = zonesOf(pmf, threshold);
  const row = (H - TOP - BOTTOM) / pmf.length;
  const y = (n: number) => H - BOTTOM - n * row; // bottom edge of the band of count n
  const max = Math.max(...pmf, 1e-9);
  const middle = (H - BOTTOM + TOP) / 2;
  const every = Math.ceil(pmf.length / 8);
  const wedges = (Object.keys(ZONES) as Zone[]).flatMap((zone) => {
    const first = zones.indexOf(zone);
    return first < 0 ? [] : [{ zone, bottom: y(first), top: y(zones.lastIndexOf(zone) + 1) }];
  });
  // Labels keep 15 units between them, from the top down.
  const labelY = new Map<Zone, number>();
  let previous = -Infinity;
  for (const w of [...wedges].sort((a, b) => a.top - b.top)) {
    previous = Math.max((w.top + w.bottom) / 2, previous + 15);
    labelY.set(w.zone, previous);
  }
  const label = (Object.keys(ZONES) as Zone[]).map((z) => `${ZONES[z].label} ${formatNumber((shares[z] ?? 0) * 100)} %`).join(", ");
  return (
    <figure className="space-y-1">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={`Distribution émise. ${label}.`} data-testid="fan">
        {wedges.map(({ zone, bottom, top }) => (
          <g key={zone}>
            <polygon points={`${LEFT},${middle} ${EDGE},${top + 1} ${EDGE},${bottom - 1}`} fill={ZONES[zone].color} opacity={0.16 + 0.4 * (shares[zone] ?? 0)} />
            <text x={W - 4} y={labelY.get(zone)} textAnchor="end" dominantBaseline="middle" fontSize={12} fill={CHART_INK.text}>
              {ZONES[zone].label} · {formatNumber((shares[zone] ?? 0) * 100)} %
            </text>
          </g>
        ))}
        <circle cx={LEFT} cy={middle} r={4} fill={CHART_INK.text} />
        {pmf.map((p, n) => (
          <g key={n} onPointerEnter={() => setHover(n)} onPointerLeave={() => setHover(null)}>
            <rect x={EDGE} y={y(n + 1)} width={W - EDGE} height={row} fill="transparent" />
            <rect x={EDGE + 26} y={y(n + 1) + 1} width={Math.max(1, (p / max) * 130)} height={Math.max(1, row - 2)} rx={Math.min(3, row / 3)} fill={ZONES[zones[n]].color} opacity={hover === null || hover === n ? 1 : 0.45} />
            {n % every === 0 && (
              <text x={EDGE + 20} y={y(n) - row / 2} textAnchor="end" dominantBaseline="middle" fontSize={11} fill={CHART_INK.axis}>{n}</text>
            )}
          </g>
        ))}
        <line x1={EDGE} x2={EDGE} y1={TOP} y2={H - BOTTOM} stroke={CHART_INK.axis} strokeWidth={1} />
        <text x={LEFT} y={H - 8} textAnchor="middle" fontSize={11} fill={CHART_INK.axis}>{formatUtc(issuedAt, false)}</text>
        <text x={EDGE} y={H - 8} textAnchor="middle" fontSize={11} fill={CHART_INK.axis}>{formatUtc(resolvesAt, false)}</text>
      </svg>
      <figcaption className="text-[11px] text-muted">
        {hover === null
          ? `Nombre d'événements à l'échéance · seuil d'escalade : ${threshold}${low !== null && high !== null ? ` · intervalle ${formatNumber(low)} à ${formatNumber(high)}` : ""}. Seule l'échéance est prévue : les pans ne sont pas des trajectoires.`
          : `${hover} événement(s) : ${formatNumber(pmf[hover] * 100, 1)} % · ${ZONES[zones[hover]].label.toLowerCase()}`}
      </figcaption>
    </figure>
  );
}
