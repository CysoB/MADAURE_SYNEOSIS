"use client";

import { useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "@/lib/api";
import { useUi } from "@/lib/store";

export type Rendering = Schemas["RenderingOut"];

type Waiting = { text: string; done: (r: Rendering | null) => void; fail: (e: unknown) => void };
const waiting: Record<string, Waiting[]> = {};

/** Every text shown on screen asks for its translation; one request carries them all. */
function ask(text: string, lang: "fr" | "en"): Promise<Rendering | null> {
  return new Promise((done, fail) => {
    const queue = (waiting[lang] ??= []);
    queue.push({ text, done, fail });
    if (queue.length > 1) return;
    setTimeout(async () => {
      const all = waiting[lang];
      waiting[lang] = [];
      for (let i = 0; i < all.length; i += 200) {
        const part = all.slice(i, i + 200);
        try {
          const found = await unwrap(api.POST("/translations/lookup", { body: { texts: part.map((p) => p.text), lang } }));
          part.forEach((p, n) => p.done(found[n] ?? null));
        } catch (error) {
          part.forEach((p) => p.fail(error));
        }
      }
    }, 20);
  });
}

/** Translation already made of a text, in the language of the interface. */
export function useTranslation(text: string | null | undefined, language?: string | null) {
  const lang = useUi((s) => s.locale);
  const wanted = useUi((s) => s.translated);
  const same = (language ?? "").toLowerCase().startsWith(lang);
  const query = useQuery({
    queryKey: ["translation", lang, text],
    enabled: wanted && !same && !!text,
    staleTime: 10 * 60_000,
    queryFn: () => ask(text!, lang),
  });
  return wanted && !same ? (query.data ?? null) : null;
}
