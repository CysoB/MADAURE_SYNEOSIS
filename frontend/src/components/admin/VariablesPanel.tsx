"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { Badge, Button, Empty, Panel, type Tone } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";
import { formatUtc } from "@/lib/format";

const TONE: Record<string, Tone> = { présente: "green", absente: "muted", invalide: "red" };

/** State of each key. The server never sends a value, only « présente », « absente » or « invalide ». */
export function VariablesPanel() {
  const client = useQueryClient();
  const found = useQuery({ queryKey: ["env-check"], queryFn: () => unwrap(api.GET("/admin/env-check")) });
  const run = useMutation({
    mutationFn: () => unwrap(api.POST("/admin/env-check")),
    onSuccess: (data) => client.setQueryData(["env-check"], data),
    onError: () => toast.error("La vérification n’a pas abouti"),
  });
  const rows = found.data?.variables ?? [];
  return (
    <Panel
      title={`Clés et secrets · ${rows.filter((r) => r.state === "présente").length} présentes sur ${rows.length}`}
      actions={<Button tone="ghost" disabled={run.isPending} onClick={() => run.mutate()}>{run.isPending ? "Vérification…" : "Vérifier"}</Button>}
    >
      <p className="px-3 pt-2 text-[11px] text-muted">
        {found.data?.at ? `Dernière vérification : ${formatUtc(found.data.at)}. ` : ""}Une clé se renseigne dans le fichier .env, puis le service se relance. Sa valeur ne s’affiche jamais.
      </p>
      {found.isError && <Empty>État des clés indisponible : l’API ne répond pas.</Empty>}
      {found.isSuccess && !rows.length && <Empty>Aucune vérification faite.</Empty>}
      <ul className="max-h-96 divide-y divide-line/60 overflow-y-auto" data-testid="variables">
        {rows.map((r) => (
          <li key={r.name} className="flex flex-wrap items-center gap-2 px-3 py-1.5 text-xs">
            <Badge tone={TONE[r.state] ?? "muted"}>{r.state}</Badge>
            <span className="font-mono">{r.name}</span>
            <span className="text-muted">{r.use}</span>
            {r.detail && <span className={r.state === "invalide" ? "text-red" : "text-muted"}>{r.detail}</span>}
            {r.state !== "présente" && <span className="ml-auto text-[11px] text-muted">{r.where} · {r.limits}</span>}
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/** Off by default: without it, the backup services only receive public articles. */
export function ConsentPanel() {
  const client = useQueryClient();
  const consent = useQuery({ queryKey: ["llm-consent"], queryFn: () => unwrap(api.GET("/admin/llm-consent")) });
  const save = useMutation({
    mutationFn: (allowed: boolean) => unwrap(api.POST("/admin/llm-consent", { body: { allowed } })),
    onSuccess: (data) => client.setQueryData(["llm-consent"], data),
    onError: () => toast.error("Le choix n’a pas été enregistré"),
  });
  return (
    <Panel title="Ce qui peut partir vers les modèles de secours">
      <label className="flex items-start gap-2 p-3 text-xs">
        <input
          type="checkbox"
          className="mt-0.5 accent-cyan"
          checked={consent.data?.allowed ?? false}
          disabled={!consent.isSuccess || save.isPending}
          onChange={(e) => save.mutate(e.target.checked)}
        />
        <span>
          Autoriser l’envoi de mes questions et de mes notes à Cerebras, Gemini et OpenRouter
          <span className="block text-muted">Sans cet accord, ces services gratuits ne reçoivent que des articles publics. Groq, le service principal, reçoit les questions dans tous les cas.</span>
        </span>
      </label>
    </Panel>
  );
}
