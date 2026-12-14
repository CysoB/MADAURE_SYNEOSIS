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
      duration: 0.9,
      ease: "easeOut",
      onUpdate: (v) => (node.textContent = formatNumber(v, digits)),
    });
    previous.current = value;
    return () => controls.stop();
  }, [value, digits, reduced]);
  return <span ref={ref}>{value === null ? "—" : formatNumber(0, digits)}</span>;
}

export function KpiTile({ label, value, unit, definition, digits = 0, compact = false }: {
  label: string;
  value: number | null;
  unit: string;
  definition: string;
  digits?: number;
  compact?: boolean;
}) {
  return (
    <Tip content={<span className="text-muted">{definition}</span>}>
      <div className={compact ? "panel flex min-w-0 w-full flex-col gap-0.5 px-2.5 py-1.5" : "panel flex min-w-0 flex-col gap-1 px-3 py-2.5"} tabIndex={0}>
        <span className="line-clamp-2 text-[10px] leading-snug text-muted">{label}</span>
        <span className={compact ? "font-mono text-lg font-semibold text-fg tabular-nums" : "font-mono text-2xl font-semibold text-fg tabular-nums"}>
          <AnimatedNumber value={value} digits={digits} />
          <span className="ml-1 text-xs font-normal text-faint">{unit}</span>
        </span>
      </div>
    </Tip>
  );
}
