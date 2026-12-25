"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { languageName, OriginBadge, SideBySide, Translated, TranslationToggle } from "@/components/translation/Translated";
import { Badge, Button, Empty, ExternalLink, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";
import { formatUtc } from "@/lib/format";
import { cn } from "@/lib/utils";

const LANGUAGES = ["fr", "en", "ar", "zh", "ja", "ko", "vi", "ru", "uk", "de", "es", "it", "pl"];

export default function Page() {
  const [draft, setDraft] = useState("");
  const [q, setQ] = useState("");
  const [languages, setLanguages] = useState<string[]>([]);
  const [social, setSocial] = useState(false);
  const found = useQuery({
    queryKey: ["passages", q, languages, social],
    enabled: q.length > 1,
    queryFn: () =>
      unwrap(api.GET("/search/passages", {
        params: { query: { q, language: languages.length ? languages : undefined, include_social: social, limit: 20 } },
      })),
  });
  return (
    <div className="h-full space-y-3 overflow-y-auto p-3">
      <Panel title="Recherche dans les documents" actions={<TranslationToggle />}>
        <form className="flex flex-wrap items-center gap-2 p-3" onSubmit={(e) => { e.preventDefault(); setQ(draft.trim()); }}>
          <input value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Question ou mots"
            placeholder="Question ou mots, dans n’importe quelle langue"
            className="min-w-64 flex-1 rounded-md border border-line bg-raised px-3 py-1.5 text-sm" />
          <Button type="submit" tone="primary" disabled={draft.trim().length < 2}>Chercher</Button>
          <label className="flex items-center gap-1.5 text-xs text-muted">
            <input type="checkbox" checked={social} onChange={(e) => setSocial(e.target.checked)} />
            inclure les réseaux sociaux
          </label>
        </form>
        <div className="flex flex-wrap gap-1 border-t border-line px-3 py-2" role="group" aria-label="Langue d'origine">
          {LANGUAGES.map((code) => {
            const on = languages.includes(code);
            return (
              <button key={code} type="button" aria-pressed={on}
                onClick={() => setLanguages((l) => (on ? l.filter((x) => x !== code) : [...l, code]))}
                className={cn("rounded-md border px-1.5 py-0.5 text-[11px]", on ? "border-cyan/50 text-cyan" : "border-line text-muted")}>
                {languageName(code)}
              </button>
            );
          })}
        </div>
      </Panel>
      {found.isFetching && <Empty>Recherche…</Empty>}
      {found.isError && <Empty>La recherche a échoué : {(found.error as Error).message}</Empty>}
      {found.isSuccess && !found.data.length && <Empty>Aucun passage pour cette recherche.</Empty>}
      <ul className="space-y-2">
        {(found.data ?? []).map((p) => (
          <li key={p.chunk_id} className="panel p-3" data-testid="passage">
            <div className="mb-1 flex flex-wrap items-center gap-1.5 text-[10px] text-faint">
              <OriginBadge language={p.language} />
              {p.social && <Badge tone="amber" title="Publication non vérifiée, jamais utilisée comme preuve">réseau social</Badge>}
              <span className="font-mono">{p.source_id} · {formatUtc(p.published_at)}</span>
            </div>
            <ExternalLink href={p.url} className="text-sm font-medium"><Translated text={p.title} language={p.language} mark /></ExternalLink>
            <p className="mt-1 line-clamp-4 text-xs text-muted" lang={p.language} dir="auto">{p.text}</p>
            <SideBySide documentId={p.document_id} language={p.language} />
          </li>
        ))}
      </ul>
    </div>
  );
}
