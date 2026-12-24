"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { Badge, Button, Empty, ExternalLink } from "@/components/ui/primitives";
import { Skeleton } from "@/components/ui/Skeleton";
import { api, unwrap } from "@/lib/api";
import { formatUtc } from "@/lib/format";
import { OWNERSHIP } from "@/lib/taxonomy";

const FIELDS: Record<string, string> = { ownership: "Contrôle", owner: "Propriétaire", funding: "Financement", type: "Type", country: "Pays (ISO2)" };
const shown = (field: string, value: string | null) => (value == null ? "non renseigné" : field === "ownership" ? (OWNERSHIP[value]?.label ?? value) : value);

/** Facts about a source, each with where it was read. Every change is kept. */
export function SheetEditor({ id }: { id: string }) {
  const client = useQueryClient();
  const sheet = useQuery({
    queryKey: ["sheet", id],
    queryFn: () => unwrap(api.GET("/sources/{source_id}/sheet", { params: { path: { source_id: id } } })),
  });
  const [field, setField] = useState("ownership");
  const [value, setValue] = useState("");
  const [evidence, setEvidence] = useState("");
  const save = useMutation({
    mutationFn: () => unwrap(api.PATCH("/sources/{source_id}/sheet", { params: { path: { source_id: id } }, body: { field, value: value.trim() || null, evidence } })),
    onSuccess: (data) => {
      client.setQueryData(["sheet", id], data);
      void client.invalidateQueries({ queryKey: ["coverage"] });
      setValue("");
      setEvidence("");
      toast.success("Fiche mise à jour");
    },
    onError: (error) => toast.error(error.message),
  });
  if (sheet.isLoading) return <Skeleton lines={4} label="Lecture de la fiche" />;
  if (!sheet.data) return <Empty>Fiche indisponible.</Empty>;
  const data = sheet.data;
  const input = "rounded border border-line bg-raised px-2 py-1 text-fg";
  return (
    <div className="grid gap-4 p-3 text-xs md:grid-cols-2" data-testid="source-sheet">
      <div className="space-y-3">
        <dl className="space-y-1.5">
          {data.fields.map((f) => (
            <div key={f.field}>
              <dt className="text-muted">{FIELDS[f.field] ?? f.field}</dt>
              <dd>
                {shown(f.field, f.value)}
                {f.evidence && <span className="block text-[11px] text-muted">Source : {/^https?:/.test(f.evidence) ? <ExternalLink href={f.evidence} className="break-all">{f.evidence}</ExternalLink> : f.evidence}</span>}
              </dd>
            </div>
          ))}
        </dl>
        <p className="text-muted">{data.documents} document(s), {data.contradicted_claims} assertion(s) contredite(s)</p>
        {data.contradictions.length > 0 && <ul className="list-disc space-y-1 pl-4">{data.contradictions.map((c) => <li key={c} dir="auto">{c}</li>)}</ul>}
      </div>
      <div className="space-y-3">
        <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <div className="flex flex-wrap gap-2">
            <select aria-label="Champ" value={field} onChange={(e) => { setField(e.target.value); setValue(""); }} className={input}>
              {Object.entries(FIELDS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
            {field === "ownership" ? (
              <select aria-label="Valeur" value={value} onChange={(e) => setValue(e.target.value)} className={input}>
                <option value="">Non renseigné</option>
                {Object.entries(OWNERSHIP).filter(([key]) => key !== "unknown").map(([key, o]) => <option key={key} value={key}>{o.label}</option>)}
              </select>
            ) : (
              <input aria-label="Valeur" value={value} onChange={(e) => setValue(e.target.value)} placeholder="Vide : non renseigné" className={input} />
            )}
          </div>
          <input aria-label="Où l'avez-vous lu" value={evidence} onChange={(e) => setEvidence(e.target.value)} placeholder="Où l'avez-vous lu ? (page ou document)" className={`${input} w-full`} />
          <Button type="submit" tone="primary" disabled={save.isPending || evidence.trim().length < 3}>Enregistrer</Button>
        </form>
        <section>
          <h3 className="mb-1 text-muted">Historique</h3>
          {data.history.length === 0 && <p className="text-muted">Aucune modification.</p>}
          <ol className="space-y-1">
            {data.history.map((h, i) => (
              <li key={i}>
                <span className="font-mono text-muted">{formatUtc(h.at)}</span> {FIELDS[h.field] ?? h.field} : {shown(h.field, h.old_value)} → {shown(h.field, h.new_value)} <Badge>{h.actor}</Badge>
              </li>
            ))}
          </ol>
        </section>
      </div>
    </div>
  );
}
