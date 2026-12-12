"use client";

import { Badge } from "@/components/ui/primitives";
import { useAnalystContext } from "@/lib/context";
import { CATEGORIES } from "@/lib/taxonomy";
import { cn } from "@/lib/utils";

/** Category chips and active context, written to the URL. */
export function ContextFilters() {
  const [ctx, setCtx] = useAnalystContext();
  const toggle = (key: string) =>
    setCtx({ cat: ctx.cat.includes(key) ? ctx.cat.filter((c) => c !== key) : [...ctx.cat, key] });
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {Object.entries(CATEGORIES).map(([key, c]) => (
        <button
          key={key}
          onClick={() => toggle(key)}
          aria-pressed={ctx.cat.includes(key)}
          className={cn(
            "inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px]",
            ctx.cat.includes(key) ? "border-line-strong bg-raised text-fg" : "border-line text-muted",
          )}
        >
          <span className="size-2 rounded-full" style={{ background: c.color }} />
          {c.label}
        </button>
      ))}
      {ctx.country.map((c) => (
        <button key={c} onClick={() => setCtx({ country: ctx.country.filter((x) => x !== c) })}>
          <Badge tone="cyan">{c} ×</Badge>
        </button>
      ))}
      {ctx.bbox && (
        <button onClick={() => setCtx({ bbox: null })}>
          <Badge tone="violet">zone ×</Badge>
        </button>
      )}
    </div>
  );
}
