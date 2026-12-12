import { CONFIRMATION, EPISTEMIC, category } from "@/lib/taxonomy";

import { Badge } from "./primitives";

export function ConfirmationBadge({ level, origins }: { level: string; origins?: number }) {
  const c = CONFIRMATION[level as keyof typeof CONFIRMATION] ?? CONFIRMATION.single_source;
  return (
    <Badge tone={c.tone} title="Origines indépendantes (les reprises d'une même dépêche comptent pour une)">
      {c.label}
      {origins !== undefined && <span className="opacity-70">· {origins}</span>}
    </Badge>
  );
}

export function EpistemicBadge({ status }: { status: string }) {
  const e = EPISTEMIC[status as keyof typeof EPISTEMIC] ?? EPISTEMIC.reported_claim;
  return <Badge tone={e.tone}>{e.label}</Badge>;
}

export function CategoryBadge({ value }: { value: string }) {
  const c = category(value);
  return (
    <span className="inline-flex items-center gap-1.5 text-[11px] text-muted">
      <span className="size-2 rounded-full" style={{ background: c.color }} aria-hidden />
      {c.label}
    </span>
  );
}
