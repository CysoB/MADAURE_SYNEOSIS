import { type DateTriple, threeDates } from "@/lib/format";

/** The three dates of a piece of information, always separate and labelled in UTC. */
export function ThreeDates({ dates, compact = false }: { dates: DateTriple; compact?: boolean }) {
  return (
    <dl className={compact ? "flex flex-wrap gap-x-3 gap-y-0.5" : "grid grid-cols-3 gap-2"}>
      {threeDates(dates).map(({ key, label, value }) => (
        <div key={key} className="min-w-0">
          <dt className="text-[10px] tracking-wide text-faint uppercase">{label}</dt>
          <dd className="font-mono text-[11px] text-muted" data-testid={`date-${key}`}>
            {value}
          </dd>
        </div>
      ))}
    </dl>
  );
}
