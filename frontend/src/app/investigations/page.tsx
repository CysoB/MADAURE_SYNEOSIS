"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { Suspense, useEffect, useMemo, useState } from "react";

import { AchPanel, AssessmentPanel } from "@/components/investigations/Assessment";
import { Translated } from "@/components/translation/Translated";
import { ExportButtons } from "@/components/ui/Export";
import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { ConfidenceBadge, type Rating, RatingBadge } from "@/components/ui/rating";
import { Skeleton } from "@/components/ui/Skeleton";
import { API_BASE, type Schemas, api, unwrap } from "@/lib/api";
import { useAnalystContext } from "@/lib/context";
import { readSse } from "@/lib/sse";

type Step = { kind: string; at?: string; data?: Record<string, unknown> };
import { formatUtc } from "@/lib/format";
type Sentence = { text: string; status: "supported" | "unverified"; claims: number[] };

const AGENTS: Record<string, string> = {
  supervisor: "Superviseur",
  research: "Recherche",
  correlation: "Corrélation",
  foresight: "Prospective",
  contradictor: "Contradicteur",
  verifier: "Vérificateur",
  hypotheses: "Hypothèses rivales",
  reporter: "Rédacteur",
};
const VERDICT: Record<string, string> = { supported: "vérifiée", partial: "partielle", weak: "preuve partielle", contradicted: "contredite", unsupported: "non soutenue" };
const STATUS: Record<string, string> = { running: "en cours", pending: "en attente", queued: "en file", done: "terminée", failed: "en échec", abstained: "abstention" };
/** Pause between two steps when a finished investigation is replayed. */
const REPLAY_MS = 350;

/** Agent that a step belongs to. */
function agentOf(step: Step): string | null {
  if (typeof step.data?.agent === "string") return step.data.agent;
  if (step.kind === "route" || step.kind === "plan" || step.kind === "replan") return "supervisor";
  if (step.kind === "verdict") return "verifier";
  if (step.kind === "ach" || step.kind === "assessment") return "hypotheses";
  return step.kind === "answer" ? "reporter" : null;
}

type Investigation = {
  id: string;
  question: string;
  status: string;
  faithfulness: number | null;
  tokens: number;
  not_before?: string | null;
  queue_reason?: string | null;
  queue_position?: number | null;
  confidence_version?: string | null;
  created_at: string;
  steps?: Step[];
  assessment?: Schemas["Assessment"] | null;
  ach?: Schemas["AchMatrix"] | null; // with the analyst's corrections
  result?: {
    answer?: string;
    sentences?: Sentence[];
    removed_sentences?: string[];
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
  const [live, setLive] = useState<{ id: string; steps: Step[]; over: boolean }>({ id: "", steps: [], over: false });
  const [replay, setReplay] = useState(0);
  const reduced = useReducedMotion();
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
    refetchInterval: (query) => (query.state.data?.status === "running" ? 2_000 : query.state.data?.status === "queued" ? 5_000 : false),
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
        const response = await fetch(`${API_BASE}/investigations/${selected}/stream?replay_delay_ms=${replay ? REPLAY_MS : 0}`, {
          signal: abort.signal,
        });
        if (!response.ok) return;
        const collected: Step[] = [];
        setLive({ id: selected, steps: [], over: false });
        for await (const message of readSse(response)) {
          if (abort.signal.aborted) return;
          if (message.event === "done") {
            setLive({ id: selected, steps: collected, over: true });
            void client.invalidateQueries({ queryKey: ["investigation", selected] });
            break;
          }
          collected.push(message.data as Step);
          setLive({ id: selected, steps: [...collected], over: false });
        }
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") return;
      }
    })();
    return () => abort.abort();
  }, [selected, client, replay]);

  const steps = useMemo(
    () => (live.id === selected && (live.steps.length || replay) ? live.steps : (detail.data?.steps ?? [])),
    [live, selected, replay, detail.data?.steps],
  );
  // During a run or a replay, claims appear one by one as the verifier rules on them.
  const playing = live.id === selected && !live.over && (replay > 0 || detail.data?.status === "running");
  const result = detail.data?.result;
  const claims: NonNullable<NonNullable<Investigation["result"]>["claims"]> = playing
    ? steps
        .filter((s) => s.kind === "verdict" && s.data?.verdict !== "unsupported")
        .map((s) => ({ text: String(s.data?.claim ?? ""), verdict: String(s.data?.verdict ?? ""), epistemic_status: String(s.data?.epistemic_status ?? "") }))
    : (result?.claims ?? []);
  const removed = detail.data?.result?.removed_claims ?? [];
  const agents = useMemo(() => {
    const planned = steps.flatMap((s) => (s.kind === "plan" ? ((s.data?.steps ?? []) as { agent: string }[]).map((t) => t.agent) : []));
    const touched = steps.map(agentOf);
    return Object.entries(AGENTS).map(([name, label]) => ({
      name,
      label,
      done: touched.includes(name),
      current: playing && touched.findLast(Boolean) === name,
      planned: planned.includes(name),
    }));
  }, [steps, playing]);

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
              aria-current={agent.current ? "step" : undefined}
              className={`flex justify-between rounded-md border px-2 py-1 text-xs transition-colors duration-300 ${agent.current ? "border-cyan bg-cyan/25 text-fg" : agent.done ? "border-cyan/50 bg-cyan/10 text-cyan" : "border-line text-muted"}`}
            >
              {agent.label}
              <span className="text-[11px]">{agent.done ? "fait" : agent.planned ? "prévu" : ""}</span>
            </li>
          ))}
        </ul>
        <ul className="max-h-48 space-y-1 overflow-y-auto p-2 text-[11px] text-muted">
          {(list.data?.items ?? []).map((item) => (
            <li key={item.id}>
              <a href={`/investigations?id=${item.id}`} className="hover:text-cyan">
                {STATUS[item.status] ?? item.status} · {item.question.slice(0, 42)}
              </a>
            </li>
          ))}
        </ul>
      </Panel>
      <div className="min-h-0 space-y-3 overflow-y-auto">
      <Panel
        title="Réponse vérifiée"
        actions={
          selected && detail.data?.status === "done" ? (
            <span className="flex items-center gap-1">
              <Button tone="ghost" disabled={playing} onClick={() => setReplay((n) => n + 1)}>Rejouer</Button>
              <ExportButtons kind="investigation" id={selected} />
            </span>
          ) : undefined
        }
      >
        <div className="space-y-2 p-3">
          {!selected && <Empty>Choisissez ou lancez une investigation.</Empty>}
          {selected && detail.isLoading && <Skeleton lines={6} label="Lecture de l'investigation" />}
          {detail.data && (
            <>
              <div className="flex flex-wrap gap-2">
                <Badge>{STATUS[detail.data.status] ?? detail.data.status}</Badge>
                {detail.data.faithfulness != null && (
                  <Badge tone="cyan">fidélité {(detail.data.faithfulness * 100).toFixed(0)} %</Badge>
                )}
                <Badge tone="muted">{detail.data.tokens} jetons</Badge>
                {detail.data.status === "done" && (
                  <Badge title="Version du calcul de confiance appliqué à ces affirmations">
                    {detail.data.confidence_version ? `confiance calculée avec ${detail.data.confidence_version}` : "confiance calculée avec v0.4"}
                  </Badge>
                )}
              </div>
              {detail.data.status === "queued" ? (
                <p className="text-sm" role="status">
                  {detail.data.queue_position ? <>Position dans la file : <span className="font-mono">{detail.data.queue_position}</span>. </> : null}
                  Motif : {detail.data.queue_reason ?? "en attente de quota"}.{" "}
                  {detail.data.not_before && <>Début estimé : <span className="font-mono">{formatUtc(detail.data.not_before)}</span>. </>}
                  Elle démarre seule, vous pouvez fermer la page.
                </p>
              ) : playing || detail.data.status === "running" ? (
                <Skeleton lines={3} label="Réponse en cours" />
              ) : result?.sentences?.length ? (
                <p className="text-sm leading-relaxed" dir="auto" data-testid="answer">
                  {result.sentences.map((s, i) => (
                    <span key={i} className={s.status === "unverified" ? "text-muted" : undefined}>
                      {s.text}
                      {s.status === "unverified" && <Badge tone="amber" className="ml-1">non vérifiée</Badge>}{" "}
                    </span>
                  ))}
                </p>
              ) : (
                <p className="text-sm leading-relaxed" dir="auto">{result?.answer ?? "Aucune réponse vérifiable."}</p>
              )}
              {!playing && (result?.removed_sentences ?? []).length > 0 && (
                <p className="text-[11px] text-muted">{result?.removed_sentences?.length} phrase(s) retirée(s) : elles ne reposaient sur aucune affirmation vérifiée.</p>
              )}
              <ul className="space-y-2">
                <AnimatePresence initial={false}>
                  {claims.map((claim, i) => (
                    <motion.li
                      key={i}
                      initial={reduced ? false : { opacity: 0, y: 8 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ duration: 0.25 }}
                      className="rounded-lg border border-line bg-raised/60 px-2.5 py-2 text-sm"
                    >
                      <Badge tone={claim.verdict === "supported" ? "green" : claim.verdict === "unsupported" || claim.verdict === "contradicted" ? "red" : "amber"}>
                        {VERDICT[claim.verdict ?? ""] ?? claim.verdict ?? "en cours"}
                      </Badge>{" "}
                      {!playing && <><RatingBadge rating={claim.rating} />{" "}</>}
                      <ConfidenceBadge level={claim.rating?.confidence} reason={claim.rating?.confidence_reason} />
                      {claim.estimative_term && <Badge title="Terme fixé par le code d'après la probabilité émise">{claim.estimative_term}</Badge>}
                      <p className="mt-1" dir="auto">{claim.text}</p>
                    </motion.li>
                  ))}
                </AnimatePresence>
              </ul>
              {!playing && removed.length > 0 && (
                <section className="space-y-2">
                  <h2 className="text-[11px] text-muted">Assertions retirées</h2>
                  {removed.map((claim, i) => (
                    <article key={i} className="rounded-lg border border-line px-2.5 py-2 text-sm">
                      <Badge tone="red">{VERDICT[claim.verdict ?? "unsupported"] ?? claim.verdict}</Badge>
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
      {!playing && detail.data?.assessment && <AssessmentPanel data={detail.data.assessment} />}
      {!playing && detail.data?.ach && selected && <AchPanel id={selected} matrix={detail.data.ach} />}
      </div>
      <Panel title="Preuves" className="min-h-0 overflow-y-auto">
        <ul className="space-y-1 p-2 text-xs">
          {(detail.data?.result?.evidence ?? []).length === 0 && steps.length === 0 && (
            <Empty>En attente des preuves.</Empty>
          )}
          {(detail.data?.result?.evidence ?? []).map((item) => (
            <li key={item.id} className="rounded-md border border-line px-2 py-1">
              <span className="font-mono text-[10px] text-faint">{item.kind ?? "evidence"}</span>
              <p><Translated text={item.text} /></p>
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
