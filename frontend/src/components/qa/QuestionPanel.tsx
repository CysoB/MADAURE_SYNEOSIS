"use client";

import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import { CornerDownLeft, Sparkles, Square, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { ConfirmationBadge } from "@/components/ui/badges";
import { Badge, Button, Kbd } from "@/components/ui/primitives";
import { ConfidenceBadge } from "@/components/ui/rating";
import { API_BASE, type QAResponse, api, unwrap } from "@/lib/api";
import { useAnalystContext } from "@/lib/context";
import { formatUtc } from "@/lib/format";
import { useUi } from "@/lib/store";

import { AnswerFacts } from "./AnswerFacts";
import { ClaimItem } from "./ClaimItem";
import { useAskStream } from "./useAskStream";

const SUGGESTIONS = [
  "Que se passe-t-il en Algérie ces derniers jours ?",
  "Combien de documents par pays cette semaine ?",
  "Résume l'actualité diplomatique récente.",
];
const SESSION_KEY = "synoesis.qa.session";
const TURNS_KEY = "synoesis.qa.turns";

type Turn = { role: "user" | "assistant"; text: string };

function newId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function readSession(): string {
  const stored = sessionStorage.getItem(SESSION_KEY);
  if (stored && stored.length >= 8) return stored;
  const created = newId();
  sessionStorage.setItem(SESSION_KEY, created);
  return created;
}

function readTurns(): Turn[] {
  try {
    const raw = sessionStorage.getItem(TURNS_KEY);
    const parsed = raw ? (JSON.parse(raw) as Turn[]) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function QuestionPanel() {
  const open = useUi((s) => s.questionOpen);
  const setOpen = useUi((s) => s.setQuestionOpen);
  const [ctx] = useAnalystContext();
  const [question, setQuestion] = useState("");
  const [probation, setProbation] = useState(true);
  // The panel is closed on the first render: reading the browser storage here cannot make the
  // server and the client disagree.
  const [sessionId, setSessionId] = useState(() => (typeof window === "undefined" ? "" : readSession()));
  const [turns, setTurns] = useState<Turn[]>(() => (typeof window === "undefined" ? [] : readTurns()));
  const addAnswer = useCallback((response: QAResponse) => {
    const answer = response.abstained ? response.abstention_reason || "Abstention" : response.answer;
    // Computed again: the new answer takes the place of the old one.
    setTurns((rows) => [...(rows.at(-1)?.role === "assistant" ? rows.slice(0, -1) : rows), { role: "assistant", text: answer }]);
  }, []);
  const { ask, stop, text, meta, result, error, streaming, ttft } = useAskStream(addAnswer);

  useEffect(() => {
    if (sessionId) sessionStorage.setItem(TURNS_KEY, JSON.stringify(turns));
  }, [sessionId, turns]);


  const entity = useQuery({
    queryKey: ["entity", ctx.entity],
    enabled: !!ctx.entity,
    queryFn: () => unwrap(api.GET("/entities/{entity_id}", { params: { path: { entity_id: ctx.entity! } } })),
  });

  const context = {
    countries: ctx.country,
    date_from: ctx.from?.toISOString() ?? null,
    date_to: ctx.to?.toISOString() ?? null,
    entity_name: entity.data?.name ?? null,
  };

  const numbers = useMemo(() => {
    const order = new Map<string, number>();
    (result?.sources ?? []).forEach((s, i) => order.set(s.chunk_id, i + 1));
    return (id: string) => order.get(id) ?? 0;
  }, [result]);

  const submit = () => {
    const q = question.trim();
    if (q.length < 3 || streaming || !sessionId) return;
    setTurns((rows) => [...rows, { role: "user", text: q }]);
    setQuestion("");
    void ask(q, context, probation, false, sessionId);
  };

  const startOver = () => {
    if (sessionId) {
      void fetch(`${API_BASE}/ask/session/reset`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId, user_id: "local" }),
      });
    }
    const next = newId();
    sessionStorage.setItem(SESSION_KEY, next);
    sessionStorage.removeItem(TURNS_KEY);
    setSessionId(next);
    setTurns([]);
    setQuestion("");
  };

  const lastQuestion = [...turns].reverse().find((turn) => turn.role === "user")?.text ?? "";

  const recompute = (asked: string) => {
    const again = lastQuestion || asked;
    void fetch(`${API_BASE}/ask/cache/reject`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: again, context, include_probation: probation }),
    });
    void ask(again, context, probation, true, sessionId);
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.aside
          initial={{ x: 40, opacity: 0 }}
          animate={{ x: 0, opacity: 1 }}
          exit={{ x: 40, opacity: 0 }}
          transition={{ duration: 0.2 }}
          className="panel fixed top-3 right-3 bottom-3 z-40 flex w-[min(720px,calc(100vw-1.5rem))] flex-col border-line-strong bg-surface-solid/90 shadow-2xl"
          aria-label="Conversation"
        >
          <header className="flex items-center gap-2 border-b border-line px-3 py-2">
            <Sparkles className="size-4 text-cyan" />
            <h2 className="text-sm font-medium">Conversation</h2>
            <span className="text-[11px] text-faint">
              <Kbd>Ctrl</Kbd> <Kbd>J</Kbd>
            </span>
            <Button className="ml-auto" onClick={startOver} disabled={streaming}>
              Nouvelle conversation
            </Button>
            <Button tone="ghost" onClick={() => setOpen(false)} aria-label="Fermer">
              <X className="size-4" />
            </Button>
          </header>

          <div className="flex flex-wrap gap-1 border-b border-line px-3 py-2 text-[11px] text-muted">
            <span>Contexte :</span>
            {ctx.country.map((c) => (
              <Badge key={c}>{c}</Badge>
            ))}
            {(ctx.from || ctx.to) && (
              <Badge>
                {ctx.from ? formatUtc(ctx.from.toISOString(), false) : "…"} →{" "}
                {ctx.to ? formatUtc(ctx.to.toISOString(), false) : "…"}
              </Badge>
            )}
            {entity.data && <Badge tone="violet">{entity.data.name}</Badge>}
            {!ctx.country.length && !ctx.from && !ctx.to && !entity.data && <span>aucun filtre</span>}
          </div>

          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3">
            {turns.length === 0 && !streaming && (
              <div className="space-y-2">
                <p className="text-sm leading-relaxed text-muted">
                  Les réponses ne citent que des documents collectés. Une question de suivi reprend le
                  sujet de cette conversation, sans le traiter comme un fait déjà établi.
                </p>
                {SUGGESTIONS.map((s) => (
                  <button
                    key={s}
                    onClick={() => setQuestion(s)}
                    className="block w-full rounded-lg border border-line px-2.5 py-2 text-left text-sm text-muted hover:border-line-strong hover:text-fg"
                  >
                    {s}
                  </button>
                ))}
              </div>
            )}
            {turns.map((turn, index) => (
              <article
                key={`${turn.role}-${index}`}
                className={
                  turn.role === "user"
                    ? "ml-10 rounded-lg border border-cyan/30 bg-cyan/10 px-3 py-2"
                    : "mr-2 rounded-lg border border-line bg-raised px-3 py-2"
                }
              >
                <p className="mb-1 text-[11px] text-faint">{turn.role === "user" ? "Vous" : "Assistant"}</p>
                <p className="text-sm leading-relaxed whitespace-pre-wrap">{turn.text}</p>
              </article>
            ))}
            {meta && (
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone="cyan">{meta.tier}</Badge>
                {meta.intent && <Badge>{meta.intent}</Badge>}
                {meta.memory === "follow" && <Badge>suite de la conversation</Badge>}
                {meta.stale && <Badge tone="amber">corpus actualisé, recherche reprise</Badge>}
                {ttft !== null && <Badge>1er jeton {Math.round(ttft)} ms</Badge>}
              </div>
            )}
            {streaming && (
              <p className="text-sm leading-relaxed whitespace-pre-wrap" aria-live="polite">
                {text}
                <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-cyan align-middle" />
              </p>
            )}
            {error && <p className="text-xs text-red">{error}</p>}
            {result && !streaming && <AnswerFacts response={result} onRecompute={() => recompute(result.question)} />}
            {result && !result.cache && !streaming && turns.length > 0 && (
              <Button onClick={() => recompute(result.question)}>Réponse incorrecte / Régénérer</Button>
            )}
            {result?.confidence && !streaming && <ConfidenceBadge level={result.confidence} reason={result.confidence_reason} />}
            {result?.abstained && result.abstention_reason && !streaming && (
              <p className="rounded-lg border border-amber/40 bg-amber/10 px-2.5 py-2 text-xs text-amber">
                Abstention : {result.abstention_reason}
              </p>
            )}
            {!!result?.events?.length && !streaming && (
              <section className="space-y-1.5">
                <h3 className="text-[11px] tracking-wide text-muted uppercase">Preuves par événement</h3>
                {result.events.map((e) => (
                  <div key={e.event_id} className="flex items-center gap-2 rounded-lg border border-line px-2.5 py-1.5">
                    <span className="min-w-0 flex-1 truncate text-xs">{e.title}</span>
                    <ConfirmationBadge level={e.confirmation_level} origins={e.independent_origins} />
                    {e.contradiction_count > 0 && <Badge tone="red">contradiction</Badge>}
                  </div>
                ))}
              </section>
            )}
            {!!result?.claims?.length && !streaming && (
              <section className="space-y-1.5">
                <h3 className="text-[11px] tracking-wide text-muted uppercase">Assertions citées</h3>
                <ul className="space-y-1.5">
                  {(result.claims ?? []).map((c, i) => (
                    <ClaimItem key={i} claim={c} number={numbers} />
                  ))}
                </ul>
              </section>
            )}
            {!!result?.data?.length && !streaming && (
              <pre className="overflow-x-auto rounded-lg border border-line bg-raised p-2 font-mono text-[11px] text-muted">
                {JSON.stringify((result.data ?? []).slice(0, 30), null, 1)}
              </pre>
            )}
            {result?.missing_information && !streaming && (
              <section className="rounded-lg border border-violet/40 bg-violet/10 px-2.5 py-2 text-xs">
                <h3 className="mb-0.5 font-medium text-violet-text">Ce que les sources ne disent pas</h3>
                <p className="text-muted">{result.missing_information}</p>
              </section>
            )}
            {!!result?.removed_claims?.length && !streaming && (
              <p className="text-[11px] text-faint">
                {result.removed_claims?.length} assertion(s) retirée(s) : citation absente ou hors contexte.
              </p>
            )}
          </div>

          <footer className="space-y-2 border-t border-line p-3">
            <textarea
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  submit();
                }
              }}
              rows={3}
              maxLength={2000}
              placeholder="Poursuivez l'analyse ou posez une nouvelle question…"
              className="w-full resize-none rounded-lg border border-line bg-raised px-2.5 py-2 text-sm placeholder:text-faint focus:border-line-strong focus:outline-none"
              aria-label="Votre question"
            />
            <div className="flex items-center gap-2">
              <label className="flex items-center gap-1.5 text-[11px] text-muted">
                <input type="checkbox" checked={probation} onChange={(e) => setProbation(e.target.checked)} />
                Inclure les sources en probation
              </label>
              {streaming ? (
                <Button className="ml-auto" onClick={stop}>
                  <Square className="size-3" /> Arrêter
                </Button>
              ) : (
                <Button tone="primary" className="ml-auto" onClick={submit} disabled={question.trim().length < 3}>
                  Envoyer <CornerDownLeft className="size-3" />
                </Button>
              )}
            </div>
          </footer>
        </motion.aside>
      )}
    </AnimatePresence>
  );
}
