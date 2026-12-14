"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { Badge, Empty, Panel } from "@/components/ui/primitives";
import { API_BASE } from "@/lib/api";
import { category } from "@/lib/taxonomy";

const KINDS: Record<string, string> = {
  thematic: "similarité thématique",
  same_coverage: "même couverture",
  contextual: "relation contextuelle",
  potential_influence: "influence possible",
  documented_causality: "causalité documentée",
};

type Item = {
  id: string;
  kind: string;
  confidence: number;
  explanation: string;
  sources: string[];
  entities: string[];
  left: { id: string; title: string; category: string; time: string | null };
  right: { id: string; title: string; category: string; time: string | null };
  temporal_scope?: string;
  temporal_note?: string;
};

function CorrelationsView() {
  const params = useSearchParams();
  const eventId = params.get("event");
  const [kind, setKind] = useState("");
  const data = useQuery({
    queryKey: ["correlations", kind, eventId],
    queryFn: async () => {
      const query = new URLSearchParams({ limit: "40" });
      if (kind) query.set("kind", kind);
      if (eventId) query.set("event_id", eventId);
      const response = await fetch(`${API_BASE}/correlations?${query}`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<{ note: string; items: Item[] }>;
    },
  });
  return (
    <div className="flex h-full min-h-0 flex-col gap-3 overflow-hidden p-3">
      <Panel title="Corrélations entre domaines" className="min-h-0 flex-1">
        <div className="flex h-full min-h-0 flex-col">
          <div className="flex flex-wrap gap-1.5 border-b border-line px-3 py-2">
            <button type="button" onClick={() => setKind("")} className="rounded-md border border-line px-2 py-0.5 text-[11px]">
              Tous les liens
            </button>
            {Object.entries(KINDS).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setKind(key)}
                className={`rounded-md border px-2 py-0.5 text-[11px] ${kind === key ? "border-cyan text-cyan" : "border-line text-muted"}`}
              >
                {label}
              </button>
            ))}
          </div>
          <p className="border-b border-line px-3 py-2 text-[11px] text-faint">{data.data?.note}</p>
          <ol className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3">
            {(data.data?.items ?? []).length === 0 && <Empty>Aucun lien enregistré pour ce filtre.</Empty>}
            {(data.data?.items ?? []).map((item) => (
              <li key={item.id} className="rounded-lg border border-line bg-raised/40 p-3 text-xs">
                <div className="mb-1 flex flex-wrap items-center gap-2">
                  <Badge tone="cyan">{KINDS[item.kind] ?? item.kind}</Badge>
                  <span className="font-mono text-[10px] text-faint">confiance {item.confidence.toFixed(2)}</span>
                  <span className="font-mono text-[10px] text-faint">{item.left.time?.slice(0, 10) ?? "date inconnue"}</span>
                  {item.temporal_scope === "historical_context" && <Badge tone="amber">contexte historique</Badge>}
                </div>
                <Link href={`/events?event=${item.left.id}`} className="block text-cyan hover:underline">
                  {category(item.left.category).label} · {item.left.title}
                </Link>
                <Link href={`/events?event=${item.right.id}`} className="mt-1 block text-cyan hover:underline">
                  {category(item.right.category).label} · {item.right.title}
                </Link>
                <p className="mt-1 text-muted">{item.explanation}</p>
                {item.temporal_note && <p className="mt-1 text-faint">{item.temporal_note}</p>}
                <p className="mt-1 text-faint">
                  {item.entities.length ? `Entités communes : ${item.entities.join(", ")}` : "Aucune entité commune"}
                  {item.sources.length ? ` · Sources : ${item.sources.join(", ")}` : ""}
                </p>
              </li>
            ))}
          </ol>
        </div>
      </Panel>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <CorrelationsView />
    </Suspense>
  );
}
