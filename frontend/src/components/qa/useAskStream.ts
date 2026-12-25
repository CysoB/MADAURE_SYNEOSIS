"use client";

import { useCallback, useRef, useState } from "react";

import { API_BASE, type QAResponse, api } from "@/lib/api";
import { readSse } from "@/lib/sse";

export type AskContext = {
  countries: string[];
  date_from?: string | null;
  date_to?: string | null;
  entity_name?: string | null;
};

type Meta = {
  tier: string;
  intent: string | null;
  trace_id: string | null;
  memory?: string | null;
  stale?: boolean;
};

export function useAskStream(onAnswer?: (response: QAResponse) => void) {
  const [text, setText] = useState("");
  const [meta, setMeta] = useState<Meta | null>(null);
  const [result, setResult] = useState<QAResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const [ttft, setTtft] = useState<number | null>(null);
  const abort = useRef<AbortController | null>(null);

  const ask = useCallback(async (
    question: string,
    context: AskContext,
    includeProbation: boolean,
    regenerate = false,
    sessionId?: string,
  ) => {
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    setText("");
    setMeta(null);
    setResult(null);
    setError(null);
    setTtft(null);
    setStreaming(true);
    const started = performance.now();
    let first: number | null = null;
    let traceId: string | null = null;
    try {
      const response = await fetch(`${API_BASE}/ask/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question,
          include_probation: includeProbation,
          context,
          regenerate,
          session_id: sessionId,
          user_id: "local",
        }),
        signal: controller.signal,
      });
      if (!response.ok) throw new Error(`API ${response.status}`);
      for await (const message of readSse(response)) {
        const data = message.data as Record<string, unknown>;
        if (message.event === "meta") {
          traceId = (data.trace_id as string | null) ?? null;
          setMeta({
            tier: String(data.tier),
            intent: (data.intent as string | null) ?? null,
            trace_id: traceId,
            memory: (data.memory as string | null) ?? null,
            stale: Boolean(data.stale),
          });
        } else if (message.event === "token") {
          if (first === null) {
            first = performance.now() - started;
            setTtft(first);
          }
          setText((t) => t + String(data.text ?? ""));
        } else if (message.event === "result") {
          const response = data.response as QAResponse;
          setResult(response);
          setText(response.answer);
          setStreaming(false); // the answer moves to the conversation
          onAnswer?.(response);
        } else if (message.event === "error") {
          setError(String(data.message ?? "Erreur"));
        }
      }
      // Client-side TTFT (network and rendering included), for the admin page.
      void api.POST("/admin/client-timing", {
        body: { trace_id: traceId, ttft_ms: first ?? performance.now() - started, total_ms: performance.now() - started },
      });
    } catch (exc) {
      if ((exc as Error).name !== "AbortError") setError((exc as Error).message);
    } finally {
      setStreaming(false);
    }
  }, [onAnswer]);

  const stop = useCallback(() => abort.current?.abort(), []);
  return { ask, stop, text, meta, result, error, streaming, ttft };
}
