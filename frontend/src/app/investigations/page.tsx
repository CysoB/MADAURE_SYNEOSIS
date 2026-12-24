"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Suspense, useEffect, useMemo, useState } from "react";

import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { ConfidenceBadge, type Rating, RatingBadge } from "@/components/ui/rating";
import { API_BASE, api, unwrap } from "@/lib/api";
import { useAnalystContext } from "@/lib/context";
import { readSse } from "@/lib/sse";

type Investigation = {
  id: string;
  question: string;
  status: string;
  faithfulness: number | null;
  tokens: number;
  created_at: string;
  steps?: { kind: string; data?: Record<string, unknown> }[];
  result?: {
    answer?: string;
    claims?: { text: string; verdict?: string; epistemic_status: string; note?: string; rating?: Rating | null; estimative_term?: string | null }[];
    removed_claims?: { text: string; verdict?: string; note?: string; evidence_ids?: string[] }[];
    evidence?: { id: string; text: string; kind?: string }[];
  } | null;
};

const OPEN_INVESTIGATION = "synoesis.investigation";

function InvestigationsView() {
  const [ctx, setCtx] = useAnalystContext();
  const selected = ctx.id;
  const client = useQueryClient();
  const [question, setQuestion] = useState("Compare la situation sécuritaire au Mali et au Niger depuis un mois");
  const [liveSteps, setLiveSteps] = useState<Investigation["steps"]>([]);
  const list = useQuery({
    queryKey: ["investigations"],
    queryFn: () => unwrap(api.GET("/investigations" as never)) as Promise<{ items: Investigation[]; total: number }>,
    refetchInterval: 8_000,
  });
  const detail = useQuery({
    queryKey: ["investigation", selected],
    enabled: !!selected,
    queryFn: () =>
      unwrap(api.GET("/investigations/{investigation_id}" as never, { params: { path: { investigation_id: selected } } } as never)) as Promise<Investigation>,
    refetchInterval: (query) => (query.state.data?.status === "running" ? 2_000 : false),
  });
  const start = useMutation({
    mutationFn: async () => {
      const created = (await unwrap(
        api.POST("/investigations" as never, { body: { question, force: true } } as never),
      )) as { id: string };
      return created.id;
    },
    onSuccess: (id) => {
      sessionStorage.setItem(OPEN_INVESTIGATION, id);
      void setCtx({ id });
      void client.invalidateQueries({ queryKey: ["investigations"] });
    },
  });

  useEffect(() => {
    if (selected) {
      sessionStorage.setItem(OPEN_INVESTIGATION, selected);
      return;
    }
    const stored = sessionStorage.getItem(OPEN_INVESTIGATION);
    if (stored) void setCtx({ id: stored });
  }, [selected, setCtx]);

  useEffect(() => {
    if (!selected) return;
    const abort = new AbortController();
    void (async () => {
      try {
        const response = await fetch(`${API_BASE}/investigations/${selected}/stream?replay_delay_ms=0`, {
          signal: abort.signal,
        });
        if (!response.ok) return;
        const collected: NonNullable<Investigation["steps"]> = [];
        for await (const message of readSse(response)) {
          if (abort.signal.aborted) return;
          if (message.event === "done") {
            void client.invalidateQueries({ queryKey: ["investigation", selected] });
            break;
          }
          collected.push({ kind: message.event, data: message.data as Record<string, unknown> });
          setLiveSteps([...collected]);
        }
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") return;
      }
    })();
    return () => abort.abort();
  }, [selected, client]);

  const steps = useMemo(
    () => (liveSteps?.length ? liveSteps : (detail.data?.steps ?? [])),
    [liveSteps, detail.data?.steps],
  );
  const claims = detail.data?.result?.claims ?? [];
  const removed = detail.data?.result?.removed_claims ?? [];
  const agents = useMemo(() => {
    const names = ["supervisor", "research", "correlation", "foresight", "reporter", "verifier"];
    return names.map((name) => ({
      name,
      active: steps.some((s) => JSON.stringify(s).includes(name)),
    }));
  }, [steps]);

  return (
    <div className="grid h-full min-h-0 grid-cols-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(0,240px)_minmax(0,1fr)_minmax(0,280px)] lg:overflow-hidden">
      <Panel title="Plan" className="min-h-0 overflow-y-auto">
        <form
          className="space-y-2 p-2"
          onSubmit={(e) => {
            e.preventDefault();
            start.mutate();
          }}
        >
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            className="h-24 w-full rounded-md border border-line bg-raised px-2 py-1 text-xs"
          />
          <Button tone="primary" type="submit" disabled={start.isPending}>
            Lancer l&apos;investigation
          </Button>
        </form>
        <ul className="space-y-1 p-2">
          {agents.map((agent) => (
            <li
              key={agent.name}
              className={`rounded-md border px-2 py-1 text-xs ${agent.active ? "border-cyan/50 bg-cyan/10 text-cyan" : "border-line text-muted"}`}
            >
              {agent.name}
            </li>
          ))}
        </ul>
        <ul className="max-h-48 overflow-y-auto p-2 text-[11px] text-faint">
          {(list.data?.items ?? []).map((item) => (
            <li key={item.id}>
              <a href={`/investigations?id=${item.id}`} className="hover:text-cyan">
                {item.status} · {item.question.slice(0, 42)}
              </a>
            </li>
          ))}
        </ul>
      </Panel>
      <Panel title="Réponse vérifiée" className="min-h-0 overflow-y-auto">
        <div className="space-y-2 p-3">
          {!detail.data && <Empty>Choisissez ou lancez une investigation.</Empty>}
          {detail.data && (
            <>
              <div className="flex flex-wrap gap-2">
                <Badge>{detail.data.status}</Badge>
                {detail.data.faithfulness != null && (
                  <Badge tone="cyan">fidélité {(detail.data.faithfulness * 100).toFixed(0)} %</Badge>
                )}
                <Badge tone="muted">{detail.data.tokens} jetons</Badge>
              </div>
              <p className="text-sm leading-relaxed">{detail.data.result?.answer ?? "Réponse en cours…"}</p>
              <ul className="space-y-2">
                {claims.map((claim, i) => (
                  <li key={i} className="rounded-lg border border-line bg-raised/60 px-2.5 py-2 text-sm">
                    <Badge tone={claim.verdict === "supported" ? "green" : claim.verdict === "unsupported" ? "red" : "amber"}>
                      {claim.verdict ?? "en cours"}
                    </Badge>{" "}
                    <RatingBadge rating={claim.rating} />{" "}
                    <ConfidenceBadge level={claim.rating?.confidence} reason={claim.rating?.confidence_reason} />
                    {claim.estimative_term && <Badge title="Terme fixé par le code d'après la probabilité émise">{claim.estimative_term}</Badge>}
                    <p className="mt-1">{claim.text}</p>
                  </li>
                ))}
              </ul>
              {removed.length > 0 && (
                <section className="space-y-2">
                  <h2 className="text-[11px] text-muted">Assertions retirées</h2>
                  {removed.map((claim, i) => (
                    <article key={i} className="rounded-lg border border-line px-2.5 py-2 text-sm">
                      <Badge tone="red">{claim.verdict ?? "unsupported"}</Badge>
                      <p className="mt-1">{claim.text}</p>
                      <p className="mt-1 text-[11px] text-faint">
                        {(claim.evidence_ids ?? []).some((id) => !(detail.data?.result?.evidence ?? []).some((item) => item.id === id))
                          ? "Référence invalide : la preuve citée n'est pas dans les preuves collectées."
                          : claim.note || "Preuve insuffisante ou non vérifiable."}
                      </p>
                      {claim.note && <p className="mt-1 text-[11px] text-faint">{claim.note}</p>}
                    </article>
                  ))}
                </section>
              )}
            </>
          )}
        </div>
      </Panel>
      <Panel title="Preuves" className="min-h-0 overflow-y-auto">
        <ul className="space-y-1 p-2 text-xs">
          {(detail.data?.result?.evidence ?? []).length === 0 && steps.length === 0 && (
            <Empty>En attente des preuves.</Empty>
          )}
          {(detail.data?.result?.evidence ?? []).map((item) => (
            <li key={item.id} className="rounded-md border border-line px-2 py-1">
              <span className="font-mono text-[10px] text-faint">{item.kind ?? "evidence"}</span>
              <p>{item.text}</p>
            </li>
          ))}
          {steps.map((step, i) => (
            <li key={`${step.kind}-${i}`} className="rounded-md border border-line px-2 py-1">
              <span className="font-mono text-cyan">{step.kind}</span>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <InvestigationsView />
    </Suspense>
  );
}
