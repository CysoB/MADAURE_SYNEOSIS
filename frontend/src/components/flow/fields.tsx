"use client";

import { useId, type ReactNode } from "react";

import { cn } from "@/lib/utils";

/** Path of a setting ("steps.llm") read and written in the draft. */
export type Draft = Record<string, unknown>;

export function get(draft: Draft, path: string): unknown {
  return path.split(".").reduce<unknown>((o, k) => (o as Draft | undefined)?.[k], draft);
}

export function set(draft: Draft, path: string, value: unknown): Draft {
  const [head, ...rest] = path.split(".");
  return { ...draft, [head]: rest.length ? set((draft[head] ?? {}) as Draft, rest.join("."), value) : value };
}

export const INPUT = "rounded-md border border-line bg-raised px-2 py-1 font-mono text-xs text-fg focus:border-line-strong focus:outline-none focus-visible:outline-2 focus-visible:outline-cyan";

export function Row({ label, hint, children, htmlFor }: { label: string; hint?: string; children: ReactNode; htmlFor?: string }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-line/50 px-3 py-2 last:border-0">
      <div className="min-w-[130px] flex-1">
        <label htmlFor={htmlFor} className="text-xs">{label}</label>
        {hint && <p className="text-[11px] leading-snug text-muted">{hint}</p>}
      </div>
      <div className="flex items-center gap-2">{children}</div>
    </div>
  );
}

export function Toggle({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative h-5 w-9 shrink-0 rounded-full border transition-colors focus-visible:outline-2 focus-visible:outline-cyan disabled:opacity-40",
        checked ? "border-green/60 bg-green/25" : "border-line-strong bg-raised",
      )}
    >
      <span className={cn("absolute top-0.5 size-3.5 rounded-full transition-all", checked ? "left-[18px] bg-green" : "left-0.5 bg-muted")} />
    </button>
  );
}

export function NumberRow({ label, hint, unit, value, onChange, min, max, step = 1, empty }: {
  label: string; hint?: string; unit?: string; value: number | null; onChange: (v: number | null) => void;
  min: number; max: number; step?: number; empty?: string;
}) {
  const id = useId();
  return (
    <Row label={label} hint={hint} htmlFor={id}>
      <input
        id={id}
        type="number"
        min={min}
        max={max}
        step={step}
        value={value ?? ""}
        placeholder={empty}
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
        className={cn(INPUT, "w-28 text-right")}
      />
      {unit && <span className="w-14 text-[11px] text-muted">{unit}</span>}
    </Row>
  );
}

export function Choice<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: readonly (readonly [T, string])[]; onChange: (v: T) => void }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex flex-wrap rounded-lg border border-line bg-raised p-0.5">
      {options.map(([key, name]) => (
        <button
          key={key}
          type="button"
          role="radio"
          aria-checked={value === key}
          onClick={() => onChange(key)}
          className={cn(
            "rounded-md px-2 py-1 text-[11px] transition-colors focus-visible:outline-2 focus-visible:outline-cyan",
            value === key ? "bg-cyan/15 text-cyan" : "text-muted hover:text-fg",
          )}
        >
          {name}
        </button>
      ))}
    </div>
  );
}

/** Text field for a short list: "ML, NE". */
export function ListRow({ label, hint, value, onChange }: { label: string; hint?: string; value: string[]; onChange: (v: string[]) => void }) {
  const id = useId();
  return (
    <Row label={label} hint={hint} htmlFor={id}>
      <input
        id={id}
        key={value.join("|")}
        defaultValue={value.join(", ")}
        onBlur={(e) => onChange(e.target.value.split(",").map((v) => v.trim()).filter(Boolean))}
        className={cn(INPUT, "w-64")}
      />
    </Row>
  );
}

export function Slider({ label, value, onChange, min = 0, max = 100, step = 5 }: { label: string; value: number; onChange: (v: number) => void; min?: number; max?: number; step?: number }) {
  return (
    <input
      type="range"
      aria-label={label}
      aria-valuetext={`${value} %`}
      min={min}
      max={max}
      step={step}
      value={value}
      onChange={(e) => onChange(Number(e.target.value))}
      className="h-1 w-44 cursor-pointer appearance-none rounded-full bg-line-strong accent-[var(--color-cyan)]"
    />
  );
}
