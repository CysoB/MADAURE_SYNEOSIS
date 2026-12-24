"use client";

import { useQuery } from "@tanstack/react-query";

import { Badge, Empty, Panel, Tip } from "@/components/ui/primitives";
import { Skeleton } from "@/components/ui/Skeleton";
import { api, unwrap } from "@/lib/api";
import { formatNumber, formatUtc } from "@/lib/format";
import { category } from "@/lib/taxonomy";

const TH = "px-3 py-2 text-left font-medium text-muted";
const TD = "px-3 py-1.5";
const PRIORITY: Record<number, string> = { 1: "chat", 2: "investigation, brief", 3: "nouveaux documents", 4: "retard", 5: "lots de fond" };
const KIND: Record<string, string> = { claims: "Assertions", classify: "Catégories", label: "Étiquettes", translate: "Traductions" };

export function CapacityPanel() {
  const { data, isLoading } = useQuery({ queryKey: ["llm-capacity"], queryFn: () => unwrap(api.GET("/admin/llm-capacity")), refetchInterval: 30_000 });
  return (
    <div className="grid gap-3 xl:grid-cols-2" data-testid="llm-capacity">
      <Panel title="Quotas par modèle">
        {isLoading && <Skeleton lines={4} />}
        {data?.models.length === 0 && <Empty>Aucun appel : les quotas seront lus à la première réponse du fournisseur.</Empty>}
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead><tr className="border-b border-line"><th className={TH}>Modèle</th><th className={TH}>Requêtes restantes</th><th className={TH}>24 h</th><th className={TH}>Refus</th><th className={TH}>État</th></tr></thead>
            <tbody>
              {data?.models.map((m) => (
                <tr key={`${m.provider}-${m.model}`} className="border-b border-line/60">
                  <td className={TD}><span className="font-mono">{m.model}</span><span className="block text-[11px] text-muted">{m.provider} · {m.purposes.join(", ") || "hors routes"}</span></td>
                  <td className={`${TD} font-mono`}>{m.requests_left ?? "inconnu"} / {m.limit_requests ?? "inconnu"}</td>
                  <td className={`${TD} font-mono`}>{m.calls_24h} appels<span className="block text-muted">{formatNumber(m.tokens_24h)} jetons</span></td>
                  <td className={`${TD} font-mono`}>{m.refused_24h}</td>
                  <td className={TD}>{m.paused_until ? <Badge tone="amber" title={m.last_error ?? undefined}>pause jusqu&apos;à {formatUtc(m.paused_until).slice(11)}</Badge> : m.available ? <Badge tone="green">disponible</Badge> : <Badge>indisponible</Badge>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {data && Object.keys(data.disabled_backups).length > 0 && (
          <p className="px-3 py-2 text-[11px] text-muted">Fournisseurs de secours désactivés, clé absente : {Object.entries(data.disabled_backups).map(([name, variable]) => `${name} (${variable})`).join(", ")}.</p>
        )}
      </Panel>
      <Panel title="File du modèle de langue">
        {isLoading && <Skeleton lines={4} />}
        {data?.queue.length === 0 && <Empty>File vide.</Empty>}
        {data && data.backlog_total > 0 && (
          <div className="px-3 pt-3 text-xs">
            <p className="flex justify-between"><span>Retard récupéré</span><span className="font-mono">{formatNumber(data.backlog_done)} / {formatNumber(data.backlog_total)}</span></p>
            <div className="mt-1 h-1.5 rounded bg-raised"><div className="h-full rounded bg-cyan" style={{ width: `${(100 * data.backlog_done) / data.backlog_total}%` }} /></div>
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead><tr className="border-b border-line"><th className={TH}>Tâche</th><th className={TH}>Priorité</th><th className={TH}>En attente</th><th className={TH}>Faites, 24 h</th><th className={TH}>Échecs</th><th className={TH}>Reprise</th></tr></thead>
            <tbody>
              {data?.queue.map((q) => (
                <tr key={`${q.kind}-${q.priority}`} className="border-b border-line/60">
                  <td className={TD}>{KIND[q.kind] ?? q.kind}</td><td className={TD}>{q.priority} · {PRIORITY[q.priority] ?? ""}</td>
                  <td className={`${TD} font-mono`}>{formatNumber(q.pending)}{q.running ? ` (+${q.running} en cours)` : ""}</td>
                  <td className={`${TD} font-mono`}>{q.done_24h}</td><td className={`${TD} font-mono`}>{q.failed}</td>
                  <td className={`${TD} font-mono`} title={q.last_error ?? undefined}>{q.next_try_at ? formatUtc(q.next_try_at).slice(11) : "dès que possible"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}

export function DisabledPanel() {
  const { data, isLoading } = useQuery({ queryKey: ["connectors-disabled"], queryFn: () => unwrap(api.GET("/admin/connectors/disabled")) });
  return (
    <Panel title="Connecteurs désactivés, clé absente">
      {isLoading && <Skeleton />}
      {data?.length === 0 && <Empty>Aucun connecteur en attente de clé.</Empty>}
      <ul className="divide-y divide-line/60" data-testid="disabled-connectors">
        {data?.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center gap-2 px-3 py-1.5 text-xs">
            <span>{c.name}</span><span className="font-mono text-muted">{c.variable ?? "variable non déclarée"}</span>
            <span className="ml-auto text-muted">{c.keyless_mode ? `sans clé : ${c.keyless_mode}` : "aucun repli sans clé"}</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

type Metrics = {
  labels?: number;
  analyst_labels?: number;
  llm_labels?: number;
  threshold?: number;
  cv_accuracy?: number;
  cv_accuracy_above_threshold?: number | null;
  share_above_threshold?: number;
  classes?: string[];
  confusion?: number[][]; // rows: labels, columns: predictions
};

export function ClassifierPanel() {
  const { data, isLoading } = useQuery({ queryKey: ["classifier"], queryFn: () => unwrap(api.GET("/admin/classifier")) });
  const m = (data?.metrics ?? {}) as Metrics;
  const labels = m.classes ?? [];
  const at = (row: string, column: string) => m.confusion?.[labels.indexOf(row)]?.[labels.indexOf(column)] ?? 0;
  const ratio = (n: number | null | undefined) => (n == null ? "non mesurée" : `${formatNumber(n * 100, 1)} %`);
  return (
    <Panel title="Classifieur d'événements">
      {isLoading && <Skeleton lines={5} />}
      {data && !data.version && <Empty>Aucun modèle entraîné : les catégories viennent du modèle de langue et des règles.</Empty>}
      {data?.version && (
        <div className="space-y-3 p-3 text-xs" data-testid="classifier">
          <p className="flex flex-wrap gap-x-5 gap-y-1">
            <span>Exactitude, validation croisée : <b>{ratio(m.cv_accuracy)}</b></span>
            <span>Au-dessus du seuil {m.threshold} : <b>{ratio(m.cv_accuracy_above_threshold)}</b></span>
            <span>Part « Autre » : <b>{data.events ? ratio(data.other_events / data.events) : "aucun événement"}</b></span>
            <span>Validés par l&apos;analyste : <b>{data.validated_events}</b> / {data.events}</span>
          </p>
          <p className="text-muted">{m.labels ?? 0} étiquettes, dont {m.analyst_labels ?? 0} de l&apos;analyste. Les autres viennent du modèle de langue : l&apos;exactitude mesure l&apos;accord avec lui, pas la vérité.</p>
          {labels.length > 0 && (
            <div className="overflow-x-auto">
              <table className="text-[11px]">
                <caption className="pb-1 text-left text-muted">Matrice de confusion : étiquette en ligne, prédiction en colonne</caption>
                <thead><tr><th />{labels.map((l) => <th key={l} scope="col" className="h-24 px-1 align-bottom font-normal text-muted"><span className="[writing-mode:vertical-rl]">{category(l).label}</span></th>)}</tr></thead>
                <tbody>
                  {labels.map((row) => {
                    const total = labels.reduce((sum, c) => sum + at(row, c), 0) || 1;
                    return (
                      <tr key={row}>
                        <th scope="row" className="pr-2 text-left font-normal whitespace-nowrap">{category(row).label}</th>
                        {labels.map((column) => {
                          const n = at(row, column);
                          return (
                            <td key={column} className={`border border-line text-center font-mono ${row === column ? "outline outline-line-strong" : ""}`} style={{ background: `rgba(8,145,178,${(0.75 * n) / total})` }}>
                              <Tip content={`${category(row).label} classé « ${category(column).label} » : ${n}`}><span className="block min-w-7 px-1 py-0.5">{n || ""}</span></Tip>
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Panel>
  );
}

export function CoverageGroupsPanel() {
  const { data } = useQuery({ queryKey: ["coverage-overview"], queryFn: () => unwrap(api.GET("/coverage")) });
  return (
    <Panel title="Couverture par groupe de sources, 30 jours" actions={<a href="/coverage" className="text-xs text-cyan hover:underline">Ouvrir</a>}>
      {data?.groups.length === 0 && <Empty>Aucun document sur 30 jours.</Empty>}
      <ul className="grid gap-px bg-line sm:grid-cols-2 lg:grid-cols-4">
        {data?.groups.map((g) => (
          <li key={g.group} className="bg-surface-solid p-3 text-xs"><p>{g.label}</p><p className="font-mono text-muted">{g.sources} sources · {formatNumber(g.documents_30d)} documents</p></li>
        ))}
      </ul>
    </Panel>
  );
}
