"use client";

import { animate, useReducedMotion } from "motion/react";
import { useEffect, useRef } from "react";

import { formatNumber } from "@/lib/format";

import { Tip } from "./primitives";

export function AnimatedNumber({ value, digits = 0 }: { value: number | null; digits?: number }) {
  const ref = useRef<HTMLSpanElement>(null);
  const previous = useRef(0);
  const reduced = useReducedMotion();
  useEffect(() => {
    const node = ref.current;
    if (!node || value === null) return;
    if (reduced) {
      node.textContent = formatNumber(value, digits);
      return;
    }
    const controls = animate(previous.current, value, {
      duration: 0.5,
      ease: "easeOut",
      onUpdate: (v) => (node.textContent = formatNumber(v, digits)),
    });
    previous.current = value;
    return () => controls.stop();
  }, [value, digits, reduced]);
  return <span ref={ref}>{formatNumber(value, digits)}</span>;
}

type Point = { day: string; value: number | null };

/** Seven days, drawn as separate strokes around the days without data. */
export function Sparkline({ points }: { points: Point[] }) {
  const known = points.flatMap((p) => (p.value === null ? [] : [p.value]));
  if (known.length < 2) return null;
  const [low, high] = [Math.min(...known), Math.max(...known)];
  const x = (i: number) => 2 + (i * 60) / Math.max(1, points.length - 1);
  const y = (v: number) => (high === low ? 9 : 16 - ((v - low) / (high - low)) * 14);
  let path = "";
  points.forEach((p, i) => {
    if (p.value === null) return;
    const joined = i > 0 && points[i - 1].value !== null;
    path += `${joined ? "L" : "M"}${x(i).toFixed(1)} ${y(p.value).toFixed(1)}`;
  });
  const text = points.map((p) => `${p.day.slice(5)} : ${p.value ?? "aucune donnée"}`).join(", ");
  return (
    <svg viewBox="0 0 64 18" className="h-[18px] w-16 shrink-0" role="img" aria-label={`7 derniers jours. ${text}`}>
      <path d={path} fill="none" stroke="var(--color-cyan)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function Delta({ value, previous, digits }: { value: number | null; previous: number | null; digits: number }) {
  if (previous === null || value === null) return <span className="text-[10px] text-muted">pas de période comparable</span>;
  const gap = value - previous;
  const arrow = gap > 0 ? "▲" : gap < 0 ? "▼" : "=";
  // A percentage of a handful says nothing.
  const share = previous >= 20 && Math.abs(gap) < 10 * previous ? ` (${gap > 0 ? "+" : ""}${formatNumber((100 * gap) / previous)} %)` : "";
  return (
    <span className="font-mono text-[10px] text-muted tabular-nums" title={`Période précédente : ${formatNumber(previous, digits)}`}>
      {arrow} {gap > 0 ? "+" : ""}{formatNumber(gap, digits)}{share}
    </span>
  );
}

export function KpiTile({ label, value, unit, definition, digits = 0, compact = false, previous, series }: {
  label: string;
  value: number | null;
  unit: string;
  definition: string;
  digits?: number;
  compact?: boolean;
  /** Same measure over the period before; null: not comparable; undefined: not applicable. */
  previous?: number | null;
  series?: Point[];
}) {
  return (
    <Tip content={<span className="text-muted">{definition}</span>}>
      <div className={compact ? "panel flex min-w-0 w-full flex-col gap-0.5 px-2.5 py-1.5" : "panel flex min-w-0 flex-col gap-1 px-3 py-2.5"} tabIndex={0}>
        <span className="line-clamp-2 text-[10px] leading-snug text-muted">{label}</span>
        <span className={compact ? "font-mono text-lg font-semibold text-fg tabular-nums" : "font-mono text-2xl font-semibold text-fg tabular-nums"}>
          <AnimatedNumber value={value} digits={digits} />
          <span className="ml-1 text-xs font-normal text-faint">{unit}</span>
        </span>
        {(previous !== undefined || !!series?.length) && (
          <span className="flex items-center justify-between gap-2">
            {previous !== undefined && <Delta value={value} previous={previous} digits={digits} />}
            {series && <Sparkline points={series} />}
          </span>
        )}
      </div>
    </Tip>
  );
}
