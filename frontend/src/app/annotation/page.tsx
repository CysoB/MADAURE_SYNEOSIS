"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { Badge, Button, Empty, Kbd, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";
import { cn } from "@/lib/utils";

const RTL = new Set(["ar", "fa", "he"]);

export default function Page() {
  const client = useQueryClient();
  const [name, setName] = useState("routing");
  const [language, setLanguage] = useState("");
  const [skipped, setSkipped] = useState<string[]>([]);
  const queues = useQuery({ queryKey: ["annotation"], queryFn: () => unwrap(api.GET("/annotation/queues")) });
  const items = useQuery({
    queryKey: ["annotation", name, language],
    queryFn: () =>
      unwrap(api.GET("/annotation/queues/{name}", {
        params: { path: { name }, query: { language: language || undefined, limit: 100 } },
      })),
  });
  const refresh = () => client.invalidateQueries({ queryKey: ["annotation"] });
  const answer = useMutation({
    mutationFn: ({ id, value }: { id: string; value: string }) =>
      unwrap(api.POST("/annotation/queues/{name}/{item_id}", {
        params: { path: { name, item_id: id } },
        body: { value, annotator: "analyste" },
      })),
    onSuccess: refresh,
    onError: (e) => toast.error((e as Error).message),
  });
  const back = useMutation({
    mutationFn: () => unwrap(api.POST("/annotation/undo")),
    onSuccess: (row) => {
      setName(row.queue);
      toast.message(`Réponse annulée : ${row.item_id}`);
      return refresh();
    },
    onError: () => toast.message("Aucune réponse à annuler"),
  });

  const queue = queues.data?.find((q) => q.name === name);
  const waiting = items.data ?? [];
  const item = waiting.find((i) => !skipped.includes(i.id));
  // An answer is sent once: the keys rest until the next item is on screen.
  const busy = answer.isPending || back.isPending || items.isFetching;
  const skip = () => item && setSkipped((s) => [...s, item.id]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (busy || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
      if ((e.target as HTMLElement | null)?.closest("input, textarea, select")) return;
      const option = item?.options.find((o) => o.key === e.key.toLowerCase());
      if (item && option) answer.mutate({ id: item.id, value: option.value });
      else if (item && e.key === "Enter" && item.proposal) answer.mutate({ id: item.id, value: item.proposal });
      else if (e.key === " ") skip();
      else if (e.key === "Backspace") back.mutate();
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  return (
    <div className="grid h-full min-h-0 gap-3 overflow-y-auto p-3 lg:grid-cols-[300px_minmax(0,1fr)]">
      <Panel title="Files à valider">
        <ul className="space-y-1 p-2">
          {(queues.data ?? []).map((q) => (
            <li key={q.name}>
              <button
                aria-pressed={q.name === name}
                onClick={() => { setName(q.name); setLanguage(""); setSkipped([]); }}
                className={cn("w-full rounded-md border px-2 py-1.5 text-left text-xs",
                  q.name === name ? "border-cyan/50 bg-cyan/10" : "border-transparent hover:bg-raised")}
              >
                <span className="flex justify-between gap-2">
                  {q.title}<span className="font-mono text-muted">{q.validated}/{q.total}</span>
                </span>
                {q.test > 0 && (
                  <span className="block font-mono text-[10px] text-faint">
                    jeu de test {q.test_validated}/{q.test} · {q.frozen === "intact" ? "figé, intact" : "modifié depuis le gel"}
                  </span>
                )}
              </button>
            </li>
          ))}
        </ul>
      </Panel>

      <Panel
        title={queue?.title ?? "Annotation"}
        actions={
          <div className="flex flex-wrap gap-1 text-[11px]" role="group" aria-label="Langue">
            {["", ...Object.keys(queue?.languages ?? {})].map((code) => (
              <button key={code} aria-pressed={language === code} onClick={() => setLanguage(code)}
                className={cn("rounded-md border px-1.5 py-0.5 font-mono", language === code ? "border-cyan/50 text-cyan" : "border-line text-muted")}>
                {code ? `${code} ${queue!.languages[code].left ?? 0}` : "toutes"}
              </button>
            ))}
          </div>
        }
      >
        {(queues.isError || items.isError) && <Empty>File indisponible : l’API ne répond pas.</Empty>}
        {items.isSuccess && !item && (
          <Empty>
            {waiting.length ? "Il ne reste que des éléments passés." : "File terminée dans cette langue."}{" "}
            {skipped.length > 0 && <Button onClick={() => setSkipped([])}>Revoir les éléments passés</Button>}
          </Empty>
        )}
        {item && (
          <div className="mx-auto max-w-3xl space-y-4 p-4">
            <div className="flex items-center gap-2">
              <Badge>{item.language}</Badge>
              <Badge>{item.split === "test" ? "jeu de test" : "jeu de développement"}</Badge>
              {item.uncertainty !== null && <Badge title="Doute du modèle sur cet élément">doute {item.uncertainty.toFixed(2)}</Badge>}
              <span className="ml-auto font-mono text-[10px] text-faint">{item.id}</span>
            </div>
            <div className={cn("space-y-4", name === "translations" && "grid gap-4 space-y-0 md:grid-cols-2")}>
            {item.fields.map((f) => (
              <div key={f.label}>
                <p className="text-[10px] tracking-wide text-faint uppercase">{f.label}</p>
                <p className="text-base leading-relaxed" lang={f.label === "Traduction" ? "fr" : item.language} dir={RTL.has(item.language) ? "auto" : undefined}>{f.text}</p>
              </div>
            ))}
            </div>
            <p className="border-t border-line pt-3 text-sm">{queue?.question}</p>
            <div className="flex flex-wrap gap-2">
              {item.options.map((o) => (
                <Button key={o.value} disabled={busy} tone={o.value === item.proposal ? "primary" : "default"}
                  onClick={() => answer.mutate({ id: item.id, value: o.value })}>
                  <Kbd>{o.key}</Kbd> {o.label}
                </Button>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted">
              {item.proposal && <span><Kbd>Entrée</Kbd> garder la proposition (encadrée)</span>}
              <Button tone="ghost" onClick={skip}><Kbd>Espace</Kbd> passer</Button>
              <Button tone="ghost" disabled={busy} onClick={() => back.mutate()}><Kbd>Retour</Kbd> annuler la dernière réponse</Button>
            </div>
          </div>
        )}
      </Panel>
    </div>
  );
}
