"use client";

import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { Badge, Button } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";
import { useUi } from "@/lib/store";
import { useTranslation } from "@/lib/translation";
import { cn } from "@/lib/utils";

const NAMES: Record<string, string> = {
  fr: "français", en: "anglais", ar: "arabe", zh: "chinois", "zh-hant": "chinois traditionnel", ja: "japonais",
  ko: "coréen", vi: "vietnamien", ru: "russe", uk: "ukrainien", de: "allemand", es: "espagnol", it: "italien",
  pl: "polonais", pt: "portugais",
};
export const languageName = (code: string | null | undefined) => NAMES[(code ?? "").toLowerCase()] ?? code ?? "langue inconnue";

/** Language in which the text was written, on every card. */
export function OriginBadge({ language }: { language: string | null | undefined }) {
  return <Badge title={`Langue d'origine : ${languageName(language)}`}>{(language ?? "?").toLowerCase()}</Badge>;
}

export function TranslationToggle() {
  const on = useUi((s) => s.translated);
  const set = useUi((s) => s.setTranslated);
  return (
    <div className="inline-flex rounded-md border border-line p-0.5 text-[11px]" role="group" aria-label="Langue de lecture">
      {([[false, "Original"], [true, "Traduction"]] as const).map(([value, label]) => (
        <button key={label} type="button" aria-pressed={on === value} onClick={() => set(value)}
          className={cn("rounded px-1.5 py-0.5", on === value ? "bg-cyan/15 text-cyan" : "text-muted hover:text-fg")}>
          {label}
        </button>
      ))}
    </div>
  );
}

function Mark({ model, version, status, missing }: { model?: string | null; version?: string | null; status: string; missing: string[] }) {
  return (
    <span className={cn("font-mono text-[10px]", status === "ok" ? "text-faint" : "text-amber")} title={missing.join(" · ") || undefined}>
      Traduit automatiquement · {model} · {version}
      {status !== "ok" && " · à vérifier"}
    </span>
  );
}

/** A text of the base in the reader's language. When its translation failed the checks, the
 *  original stays first and the translation is only offered below it, marked. */
export function Translated({ text, language, mark = false }: { text: string; language?: string | null; mark?: boolean }) {
  const found = useTranslation(text, language);
  if (!found) return <span lang={language ?? undefined} dir="auto">{text}</span>;
  if (found.status !== "ok") {
    return (
      <span title={mark ? undefined : `Traduction à vérifier : ${found.text}`}>
        <span lang={language ?? undefined} dir="auto">{text}</span>
        {mark && <span className="mt-0.5 block text-muted">{found.text} <Mark {...found} /></span>}
      </span>
    );
  }
  return (
    <span title={mark ? undefined : `Original : ${text}`}>
      {found.text}
      {mark && <span className="block"><Mark {...found} /></span>}
    </span>
  );
}

/** Whole document, original and translation side by side. */
export function SideBySide({ documentId, language }: { documentId: string; language: string | null }) {
  const lang = useUi((s) => s.locale);
  const [open, setOpen] = useState(false);
  const translate = useMutation({
    mutationFn: () =>
      unwrap(api.POST("/documents/{document_id}/translate", { params: { path: { document_id: documentId }, query: { lang, full: true } } })),
    onSuccess: () => setOpen(true),
  });
  if ((language ?? "").toLowerCase().startsWith(lang)) return null;
  const doc = translate.data;
  return (
    <span className="mt-1 block">
      <Button tone="ghost" className="px-0 py-0 text-[11px]" disabled={translate.isPending}
        onClick={() => (doc ? setOpen((v) => !v) : translate.mutate())}>
        {translate.isPending ? "Traduction en cours…" : open ? "Fermer la traduction" : "Traduire tout"}
      </Button>
      {translate.isError && <span className="block text-[11px] text-amber">{(translate.error as Error).message}. L’original est conservé.</span>}
      {open && doc && (
        <span className="mt-1 block space-y-2 rounded-lg border border-line p-2 text-xs" data-testid="side-by-side">
          <Mark model={doc.model} version={doc.version} status={doc.status ?? "ok"} missing={doc.missing ?? []} />
          {[{ original: doc.original_title, text: doc.title, status: doc.status ?? "ok", missing: doc.missing ?? [] }, ...(doc.paragraphs ?? [])].map((p, i) => (
            <span key={i} className="grid gap-3 border-t border-line/60 pt-2 sm:grid-cols-2">
              <span lang={language ?? undefined} dir="auto">{p.original}</span>
              <span className={p.status === "ok" ? undefined : "text-muted"}>
                {p.text ?? "Non traduit"}
                {p.status !== "ok" && <span className="block text-[10px] text-amber">à vérifier : {(p.missing ?? []).join(", ") || "traduction absente"}</span>}
              </span>
            </span>
          ))}
        </span>
      )}
    </span>
  );
}
