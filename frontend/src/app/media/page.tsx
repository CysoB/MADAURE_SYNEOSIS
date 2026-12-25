"use client";

import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { Badge, Empty, ExternalLink, Panel } from "@/components/ui/primitives";
import { Translated } from "@/components/translation/Translated";
import { API_BASE, api, unwrap } from "@/lib/api";
import { useAnalystContext } from "@/lib/context";

type Media = {
  title: string;
  note: string;
  divergent_tones: boolean;
  sources: { source_id: string; source_name: string; tone: string; score: number; quotes: string[]; claims: number }[];
  shared_facts: { fact: string; sources: string[] }[];
  framing: { entity: string; source_id: string; reading: string; passage: string }[];
  contested: { kind: string; passage?: string; source_id?: string }[];
  vocabulary: { source_id: string; words: string[] }[];
  evolution: { day: string; source_id: string; tone: string }[];
  passages: { claim_id: string; source_name: string; text: string; url: string; title: string }[];
};

const TONE: Record<string, string> = {
  neutral: "neutre",
  positive: "favorable",
  negative: "critique",
  mixed: "mixte",
};

function toneLabel(tone: string) {
  return TONE[tone] ?? "indéterminé";
}

function MediaView() {
  const params = useSearchParams();
  const [ctx, setCtx] = useAnalystContext();
  const selected = params.get("event") ?? ctx.event;
  const [picked, setPicked] = useState<string[]>([]);
  const events = useQuery({
    queryKey: ["media-events"],
    queryFn: () => unwrap(api.GET("/events", { params: { query: { limit: 40 } } })),
  });
  const media = useQuery({
    queryKey: ["media", selected],
    enabled: !!selected,
    queryFn: async () => {
      const response = await fetch(`${API_BASE}/events/${selected}/media`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<Media>;
    },
  });
  const sources = media.data?.sources ?? [];
  const visible = picked.length ? sources.filter((row) => picked.includes(row.source_id)) : sources;
  const names = Object.fromEntries(sources.map((row) => [row.source_id, row.source_name]));
  return (
    <div className="grid h-full min-h-0 grid-cols-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(0,260px)_minmax(0,1fr)] lg:overflow-hidden">
      <Panel title="Événement" className="min-h-0 overflow-y-auto">
        <ul className="space-y-1 p-2 text-xs">
          {(events.data?.items ?? []).map((event) => (
            <li key={event.id}>
              <button
                type="button"
                className={`w-full rounded px-2 py-1 text-left hover:bg-raised ${selected === event.id ? "bg-cyan/10 text-cyan" : ""}`}
                onClick={() => {
                  setPicked([]);
                  void setCtx({ event: event.id });
                }}
              >
                <Translated text={event.title} />
              </button>
            </li>
          ))}
        </ul>
      </Panel>
      <Panel title={media.data?.title ?? "Comparaison des sources"} className="min-h-0 overflow-y-auto">
        {!selected && <Empty>Choisissez un événement.</Empty>}
        {media.data && (
          <div className="space-y-4 p-3 text-xs">
            <p className="text-faint">{media.data.note} Le ton décrit le texte de cet événement, pas l&apos;orientation politique du média.</p>
            <div className="flex flex-wrap gap-1.5">
              {sources.map((source) => (
                <button
                  key={source.source_id}
                  type="button"
                  onClick={() =>
                    setPicked((list) =>
                      list.includes(source.source_id) ? list.filter((id) => id !== source.source_id) : [...list, source.source_id],
                    )
                  }
                  className={`rounded-md border px-2 py-0.5 ${picked.includes(source.source_id) || picked.length === 0 ? "border-cyan/50 text-cyan" : "border-line text-muted"}`}
                >
                  {source.source_name}
                </button>
              ))}
            </div>
            {media.data.divergent_tones ? <Badge tone="amber">Les récits divergent</Badge> : <Badge tone="green">Tons convergents</Badge>}
            <section>
              <h2 className="mb-2 text-[11px] text-muted">Tonalité observée</h2>
              <div className="space-y-2">
                {visible.map((source) => {
                  const width = Math.min(100, Math.round(Math.abs(source.score) * 100));
                  const confidence = source.claims >= 3 ? "moyenne" : "faible";
                  return (
                    <div key={source.source_id}>
                      <div className="mb-0.5 flex justify-between">
                        <span>{source.source_name}</span>
                        <span>{toneLabel(source.tone)} · confiance {confidence}</span>
                      </div>
                      <div className="h-2 rounded bg-raised">
                        <div className={`h-2 rounded ${source.tone === "negative" ? "bg-rose-400" : source.tone === "positive" ? "bg-emerald-400" : "bg-cyan/70"}`} style={{ width: `${Math.max(8, width)}%` }} />
                      </div>
                      {source.quotes[0] && <p className="mt-1 text-faint">« <Translated text={source.quotes[0]} /> »</p>}
                    </div>
                  );
                })}
              </div>
            </section>
            <section>
              <h2 className="mb-1 text-[11px] text-muted">Faits communs</h2>
              <table className="w-full text-left">
                <tbody>
                  {media.data.shared_facts.map((fact) => (
                    <tr key={fact.fact} className="border-t border-line">
                      <td className="py-1">{fact.fact}</td>
                      <td className="py-1 text-faint">{fact.sources.map((id) => names[id] ?? id).join(", ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {media.data.shared_facts.length === 0 && <p className="text-faint">Aucun nom repris par au moins deux sources.</p>}
            </section>
            <section>
              <h2 className="mb-1 text-[11px] text-muted">Acteurs mis en avant</h2>
              {media.data.framing.map((row) => (
                <p key={`${row.entity}-${row.source_id}`}>{row.entity} · {names[row.source_id] ?? row.source_id} · {row.reading}</p>
              ))}
            </section>
            <section>
              <h2 className="mb-1 text-[11px] text-muted">Vocabulaire distinctif</h2>
              <div className="flex flex-wrap gap-2">
                {media.data.vocabulary.map((row) => (
                  <div key={row.source_id} className="rounded border border-line p-2">
                    <p className="text-faint">{names[row.source_id] ?? row.source_id}</p>
                    <p>{row.words.join(" · ")}</p>
                  </div>
                ))}
              </div>
            </section>
            <section>
              <h2 className="mb-1 text-[11px] text-muted">Couverture dans le temps</h2>
              <ol className="space-y-1">
                {media.data.evolution.map((row, index) => (
                  <li key={index} className="flex gap-2">
                    <span className="font-mono text-faint">{row.day}</span>
                    <span>{names[row.source_id] ?? row.source_id}</span>
                    <span>{toneLabel(row.tone)}</span>
                  </li>
                ))}
              </ol>
            </section>
            <section>
              <h2 className="mb-1 text-[11px] text-muted">Éléments contestés</h2>
              {media.data.contested.length === 0 && <p className="text-faint">Aucune contestation relevée.</p>}
              {media.data.contested.map((row, index) => (
                <p key={index}>{row.kind}{row.passage ? ` · ${row.passage}` : ""}</p>
              ))}
            </section>
            <section>
              <h2 className="mb-1 text-[11px] text-muted">Passages originaux</h2>
              {media.data.passages.map((passage) => (
                <article key={passage.claim_id} className="mb-2 rounded-md border border-line p-2">
                  <p className="text-faint">{passage.source_name} · <Translated text={passage.title} /></p>
                  <p><Translated text={passage.text} /></p>
                  <ExternalLink href={passage.url}>source</ExternalLink>
                </article>
              ))}
            </section>
          </div>
        )}
      </Panel>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <MediaView />
    </Suspense>
  );
}
