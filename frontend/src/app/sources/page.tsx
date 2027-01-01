"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { toast } from "sonner";

import { AddSource } from "@/components/sources/AddSource";
import { ControlTable } from "@/components/sources/ControlTable";
import { OffersPanel } from "@/components/sources/OffersPanel";
import { SheetEditor } from "@/components/sources/SheetEditor";
import { PausePanel } from "@/components/sources/PausePanel";
import { ExitsPanel, ProbationPanel } from "@/components/sources/ProbationPanel";
import { QuotaCell } from "@/components/sources/QuotaCell";
import { Badge, Button, ExternalLink, Panel, Tip } from "@/components/ui/primitives";
import { api, type SourceOut, unwrap } from "@/lib/api";
import { ageLabel, formatUtc } from "@/lib/format";
import { useSources } from "@/lib/queries";

const STATUS_TONE = { active: "green", probation: "cyan", degraded: "amber", retired: "muted", disabled_missing_credentials: "amber" } as const;
const STATUS_LABEL: Record<string, string> = { disabled_missing_credentials: "désactivé, clé absente", paused: "en pause" };

function StatusToggle({ source }: { source: SourceOut }) {
  const client = useQueryClient();
  const change = useMutation({
    mutationFn: (status: "active" | "probation") =>
      unwrap(api.PATCH("/sources/{source_id}/status", { params: { path: { source_id: source.id } }, body: { status } })),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["sources"] }),
    onError: (e) => toast.error((e as Error).message),
  });
  if (source.status === "retired") return null;
  const target = source.status === "active" || source.status === "paused" ? "probation" : "active";
  return (
    <Button tone="ghost" disabled={change.isPending} onClick={() => change.mutate(target)}>
      → {target}
    </Button>
  );
}

export default function Page() {
  const sources = useSources();
  const client = useQueryClient();
  const [filter, setFilter] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const rows = (sources.data ?? []).filter((source) => {
    const hay = `${source.name} ${source.id} ${source.status}`.toLowerCase();
    return hay.includes(filter.trim().toLowerCase());
  });
  const newsletters = useQuery({
    queryKey: ["newsletters"],
    queryFn: () => unwrap(api.GET("/sources/newsletters" as never)) as Promise<{ id: string; name: string; status: string; channel: string }[]>,
  });
  return (
    <div className="h-full space-y-3 overflow-y-auto p-3">
      <AddSource onDone={() => { for (const key of ["sources", "source-controls"]) void client.invalidateQueries({ queryKey: [key] }); }} />
      <ControlTable />
      <OffersPanel />
      <ExitsPanel />
      <ProbationPanel />
      <PausePanel />
      <Panel title="Newsletters">
        <ul className="space-y-1 p-3 text-xs">
          <li className="text-[11px] text-faint">
            L’inscription des newsletters reste manuelle : Kill the Newsletter demande une confirmation par e-mail. Aucune clé n’est inventée pour AIS ; sans clé le signal reste désactivé.
          </li>
          {(newsletters.data ?? []).map((n) => (
            <li key={n.id} className="flex items-center justify-between gap-2">
              <span>{n.name}</span>
              <Badge>{n.status}</Badge>
            </li>
          ))}
        </ul>
      </Panel>
      <Panel
        title={`Registre · ${rows.length} sources`}
        actions={
          <input
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder="Filtrer une source"
            className="rounded-md border border-line bg-raised px-2 py-0.5 text-xs"
          />
        }
      >
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="text-left text-[10px] tracking-wide text-faint uppercase">
              <tr className="border-b border-line">
                {["Source", "Connecteur", "Statut", "Fiabilité", "Licence", "Quota", "Docs", "Dernière collecte", "Erreurs", ""].map((h) => (
                  <th key={h} className="px-3 py-2 font-medium">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((s) => (
                <Fragment key={s.id}>
                <tr className="border-b border-line/60 hover:bg-raised/60">
                  <td className="px-3 py-1.5">
                    <p>{s.name}</p>
                    <a href={`/events?source=${s.id}`} className="text-[11px] text-cyan hover:underline">événements</a>
                    <p className="font-mono text-[10px] text-faint">
                      {s.id} · {s.language ?? "—"} · {s.country ?? "—"}
                    </p>
                  </td>
                  <td className="px-3 py-1.5 font-mono text-muted">
                    <p>{s.connector_type ?? "fiche incomplète"}</p>
                    <p className="text-[10px]">{s.kind} · {s.source_kind ?? "—"}</p>
                    {s.auth_type && s.auth_type !== "none" && <p className="text-[10px]" title="Nom de la variable, jamais sa valeur">{s.auth_type} · {s.secret_ref}</p>}
                    {s.oauth_expires_at && <p className="text-[10px]">jeton OAuth : {formatUtc(s.oauth_expires_at)}</p>}
                  </td>
                  <td className="px-3 py-1.5">
                    <div className="flex max-w-[180px] flex-wrap gap-1">
                      <Badge tone={STATUS_TONE[s.status as keyof typeof STATUS_TONE] ?? "muted"}>{STATUS_LABEL[s.status] ?? s.status}</Badge>
                      {s.fallback_active && <Badge tone="amber">repli actif</Badge>}
                      {s.blocked_reason && <Badge tone="amber" className="whitespace-normal leading-tight">{s.blocked_reason}</Badge>}
                    </div>
                  </td>
                  <td className="px-3 py-1.5">
                    <Tip content={<span className="font-mono text-[11px]">{s.reliability_score.formula}</span>}>
                      <span className="font-mono" tabIndex={0}>
                        {s.reliability} · {s.reliability_score.score.toFixed(2)}
                      </span>
                    </Tip>
                    <p className="text-[10px] text-muted" title={String(s.reliability_detail?.reason ?? "pas encore calculée")}>calculée : {s.reliability_grade}</p>
                  </td>
                  <td className="max-w-[200px] px-3 py-1.5">
                    <p className="line-clamp-2" title={s.license}>{s.license}</p>
                    <p className="text-[10px] text-muted">
                      {s.commercial_use ? "usage commercial permis" : "non commercial"} · {s.rights_policy === "full_text" ? "texte intégral" : "extrait et lien"}
                      {s.terms_url && <> · <ExternalLink href={s.terms_url}>conditions</ExternalLink></>}
                    </p>
                  </td>
                  <td className="px-3 py-1.5 font-mono tabular-nums"><QuotaCell source={s} /></td>
                  <td className="px-3 py-1.5 font-mono">{s.documents}</td>
                  <td className="px-3 py-1.5 font-mono text-muted" title={formatUtc(s.last_run_at)}>
                    {s.last_success_at ? ageLabel(s.last_success_at) : "jamais"}
                  </td>
                  <td className="max-w-[180px] px-3 py-1.5">
                    {s.consecutive_failures > 0 && <Badge tone="red">{s.consecutive_failures} échec(s)</Badge>}
                    {s.last_error && <p className="truncate text-[11px] text-amber" title={s.last_error}>{s.last_error}</p>}
                  </td>
                  <td className="px-3 py-1.5">
                    <StatusToggle source={s} />
                    <Button tone="ghost" aria-expanded={open === s.id} onClick={() => setOpen(open === s.id ? null : s.id)}>Fiche</Button>
                  </td>
                </tr>
                {open === s.id && <tr className="border-b border-line"><td colSpan={10}><SheetEditor id={s.id} /></td></tr>}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
