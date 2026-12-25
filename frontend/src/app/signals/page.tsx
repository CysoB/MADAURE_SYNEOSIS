"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { Narratives } from "@/components/coverage/Narratives";
import { OriginBadge, Translated, TranslationToggle } from "@/components/translation/Translated";
import { Badge, Button, Empty, ExternalLink, Panel, type Tone } from "@/components/ui/primitives";
import { api, type Schemas, unwrap } from "@/lib/api";
import { formatUtc } from "@/lib/format";

type Signal = Schemas["SignalSheet"];
type Status = "new" | "watch" | "confirmed" | "dismissed";
const KIND: Record<string, string> = { new_actor: "Nouvel acteur dans un pays", new_pair: "Nouvelle paire d’acteurs", first_event: "Premier événement de ce type", burst: "Mot en forte hausse", imagery: "Sol modifié vu par satellite" };
const STATUS: Record<Status, { label: string; tone: Tone }> = {
  new: { label: "à trier", tone: "cyan" }, watch: { label: "à surveiller", tone: "amber" },
  confirmed: { label: "confirmé par l’analyste", tone: "green" }, dismissed: { label: "écarté", tone: "muted" },
};

function Sheet({ signal }: { signal: Signal }) {
  const client = useQueryClient();
  const [note, setNote] = useState(signal.note ?? "");
  const watchlists = useQuery({ queryKey: ["watchlists"], queryFn: () => unwrap(api.GET("/watchlists")) });
  const scenarios = useQuery({ queryKey: ["scenarios"], queryFn: () => unwrap(api.GET("/scenarios")) as Promise<{ id: string; title: string }[]> });
  const sort = useMutation({
    mutationFn: (body: Schemas["Decision"]) =>
      unwrap(api.PATCH("/weak-signals/{signal_id}", { params: { path: { signal_id: signal.id } }, body })),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["weak-signals"] }),
    onError: (e) => toast.error((e as Error).message),
  });
  const status = STATUS[signal.status as Status] ?? STATUS.new;
  const field = "rounded-md border border-line bg-raised px-2 py-1 text-xs";
  return (
    <article className="space-y-2 p-3" data-testid="signal">
      <header className="flex flex-wrap items-center gap-1.5">
        <Badge>{KIND[signal.kind] ?? signal.kind}</Badge>
        <Badge tone={status.tone}>{status.label}</Badge>
        <h3 className="text-sm font-medium" dir="auto">{signal.title}</h3>
        <span className="ml-auto font-mono text-[10px] text-faint">vu la première fois le {formatUtc(signal.first_seen)}</span>
      </header>
      <p className="text-xs text-muted" dir="auto">{signal.description}</p>
      <ul className="space-y-0.5 text-xs">
        {signal.documents.slice(0, 6).map((d) => (
          <li key={d.id}>
            <OriginBadge language={d.language} /> <ExternalLink href={d.url}><Translated text={d.title} language={d.language} /></ExternalLink>
            <span className="text-faint"> · {d.source}</span>
          </li>
        ))}
        {signal.events.map((e) => <li key={e.id}><Link className="text-cyan hover:underline" href={`/events?event=${e.id}`}>Événement : {e.title}</Link></li>)}
      </ul>
      <div className="flex flex-wrap items-center gap-1.5">
        {(["watch", "confirmed", "dismissed"] as const).map((s) => (
          <Button key={s} disabled={sort.isPending || signal.status === s} onClick={() => sort.mutate({ status: s })}>
            {{ watch: "Surveiller", confirmed: "Confirmer", dismissed: "Écarter" }[s]}
          </Button>
        ))}
        <select className={field} aria-label="Lier à une watchlist" value={signal.watchlist_id ?? ""} onChange={(e) => sort.mutate({ watchlist_id: e.target.value || null })}>
          <option value="">Lier à une watchlist…</option>
          {(watchlists.data ?? []).map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
        </select>
        <select className={`${field} max-w-56`} aria-label="Lier à un scénario" value={signal.scenario_id ?? ""} onChange={(e) => sort.mutate({ scenario_id: e.target.value || null })}>
          <option value="">Lier à un scénario…</option>
          {(scenarios.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}
        </select>
        <input className={`${field} min-w-48 flex-1`} aria-label="Note" placeholder="Note de l’analyste" value={note} onChange={(e) => setNote(e.target.value)}
          onBlur={() => note !== (signal.note ?? "") && sort.mutate({ note })} />
      </div>
    </article>
  );
}

export default function Page() {
  const [status, setStatus] = useState<Status>("new");
  const [kind, setKind] = useState("");
  const signals = useQuery({
    queryKey: ["weak-signals", status, kind],
    queryFn: () => unwrap(api.GET("/weak-signals", { params: { query: { status, kind: kind || undefined, limit: 60 } } })),
  });
  const data = signals.data;
  return (
    <div className="h-full space-y-3 overflow-y-auto p-3">
      <p className="rounded border border-amber/40 bg-amber/5 px-3 py-2 text-xs" role="note" data-testid="signal-warning">
        {data?.warning ?? "Nouveau dans la collecte. Ce n'est ni un fait établi, ni une attribution."}
      </p>
      <Panel
        title="Signaux faibles"
        actions={
          <div className="flex flex-wrap items-center gap-1.5">
            {(Object.keys(STATUS) as Status[]).map((s) => (
              <Button key={s} tone={s === status ? "primary" : "ghost"} aria-pressed={s === status} onClick={() => setStatus(s)}>
                {STATUS[s].label} {data?.counts[s] ?? 0}
              </Button>
            ))}
            <select aria-label="Type de signal" value={kind} onChange={(e) => setKind(e.target.value)} className="rounded-md border border-line bg-raised px-2 py-1 text-xs">
              <option value="">tous les types</option>
              {Object.entries(KIND).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
            </select>
            <TranslationToggle />
          </div>
        }
      >
        <p className="border-b border-line px-3 py-1.5 text-[11px] text-muted">
          {data?.precision_at_10 == null ? "Précision non mesurée : elle se calcule sur les signaux que vous triez." : `Parmi les 10 mieux notés déjà triés, ${Math.round(data.precision_at_10 * 100)} % ont été gardés.`}
        </p>
        {signals.isError && <Empty>Signaux indisponibles : l’API ne répond pas.</Empty>}
        {signals.isSuccess && !data?.items.length && <Empty>Aucun signal dans cette liste.</Empty>}
        <div className="divide-y divide-line">{(data?.items ?? []).map((s) => <Sheet key={s.id} signal={s} />)}</div>
      </Panel>
      <Narratives coordinated />
    </div>
  );
}
