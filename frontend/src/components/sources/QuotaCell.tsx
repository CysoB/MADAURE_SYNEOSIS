import type { SourceOut } from "@/lib/api";
import { formatNumber, formatUtc } from "@/lib/format";

const PERIOD: Record<string, string> = { minute: "min", "10min": "10 min", hour: "h", day: "jour", month: "mois" };

export function QuotaCell({ source: s }: { source: SourceOut }) {
  if (!s.quota_value) return <span className="text-muted">non défini</span>;
  const left = s.quota_remaining ?? s.quota_value;
  const low = left / s.quota_value < 0.1;
  return (
    <span className={low ? "text-amber" : undefined} title={s.quota_resets_at ? `Remise à zéro : ${formatUtc(s.quota_resets_at)}` : undefined}>
      {formatNumber(left)} / {formatNumber(s.quota_value)}
      <span className="block text-[10px] text-muted">{low ? "presque épuisé · " : "restant · "}par {PERIOD[s.quota_period ?? ""] ?? s.quota_period}</span>
    </span>
  );
}
