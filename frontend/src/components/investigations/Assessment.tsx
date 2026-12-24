"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { Badge, Panel, Tip, type Tone } from "@/components/ui/primitives";
import { ConfidenceBadge, type Rating } from "@/components/ui/rating";
import { type Schemas, api, unwrap } from "@/lib/api";
import { formatNumber } from "@/lib/format";

type AssessmentOut = Schemas["Assessment"];
type Matrix = Schemas["AchMatrix"];
type Relation = "consistent" | "inconsistent" | "neutral";

const RELATION: Record<Relation, { label: string; sign: string; tone: Tone }> = {
  consistent: { label: "cohérente", sign: "+", tone: "green" },
  inconsistent: { label: "incohérente", sign: "−", tone: "red" },
  neutral: { label: "neutre", sign: "0", tone: "muted" },
};
const NEXT: (Relation | null)[] = [null, "consistent", "inconsistent", "neutral"];

function Lines({ title, items, note }: { title: string; items: string[]; note?: string }) {
  if (!items.length) return null;
  return (
    <section>
      <h3 className="mb-1 text-xs font-medium text-muted">{title}</h3>
      <ul className="list-disc space-y-1 pl-4 text-sm">{items.map((item, i) => <li key={i} dir="auto">{item}</li>)}</ul>
      {note && <p className="mt-1 text-[11px] text-muted">{note}</p>}
    </section>
  );
}

export function AssessmentPanel({ data }: { data: AssessmentOut }) {
  const judgements = data.judgements ?? [];
  return (
    <Panel title="Évaluation" actions={<ConfidenceBadge level={data.confidence as Rating["confidence"] | null} reason={data.confidence_reason} />}>
      <div className="space-y-4 p-3" data-testid="assessment">
        <section>
          <h3 className="mb-1 text-xs font-medium text-muted">Jugements clés</h3>
          {judgements.length === 0 && <p className="text-sm text-muted">Aucun : aucune affirmation n&apos;a été vérifiée.</p>}
          <ol className="space-y-2">
            {judgements.map((j) => (
              <li key={j.claim} className="border-l-2 border-cyan/50 pl-2.5 text-sm">
                <p dir="auto">{j.text}</p>
                <p className="mt-1 flex flex-wrap items-center gap-1.5">
                  <Badge title="Terme fixé par le code d'après la probabilité émise">
                    {j.term}{j.probability != null && ` · ${formatNumber(j.probability * 100)} %`}
                  </Badge>
                  <ConfidenceBadge level={j.confidence as Rating["confidence"] | null} reason={j.confidence_reason} />
                </p>
              </li>
            ))}
          </ol>
        </section>
        <Lines title="Hypothèses clés" items={data.assumptions ?? []} note="Proposées par le modèle, non vérifiées." />
        <Lines title="Indicateurs à surveiller" items={data.indicators ?? []} note="Proposés par le modèle, non vérifiés." />
        <Lines title="Lacunes" items={data.gaps ?? []} />
      </div>
    </Panel>
  );
}

export function AchPanel({ id, matrix }: { id: string; matrix: Matrix }) {
  const client = useQueryClient();
  const edit = useMutation({
    mutationFn: (body: { evidence_id: string; hypothesis_id: string; relation: Relation | null }) =>
      unwrap(api.PATCH("/investigations/{investigation_id}/ach", { params: { path: { investigation_id: id } }, body })),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["investigation", id] }),
    onError: (error) => toast.error(error.message),
  });
  const hypotheses = matrix.hypotheses ?? [];
  const evidence = matrix.evidence ?? [];
  const cell = (e: string, h: string) => (matrix.cells ?? []).find((c) => c.evidence_id === e && c.hypothesis_id === h);
  return (
    <Panel title="Hypothèses rivales">
      <div className="space-y-3 p-3" data-testid="ach">
        <ol className="space-y-1.5 text-sm">
          {[...hypotheses].sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99)).map((h) => (
            <li key={h.id} className="flex items-start gap-2">
              <Badge tone={h.rank === 1 ? "cyan" : "muted"}>{h.id}</Badge>
              <span className="min-w-0">
                <span dir="auto">{h.text}</span>
                <span className="block font-mono text-[11px] text-muted">
                  {h.inconsistent} incohérence(s) · {h.consistent} cohérence(s) · {h.neutral} neutre(s){h.unread ? ` · ${h.unread} non lue(s)` : ""}
                </span>
              </span>
            </li>
          ))}
        </ol>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="text-left text-muted">
              <tr className="border-b border-line">
                <th scope="col" className="px-2 py-1.5 font-medium">Preuve</th>
                {hypotheses.map((h) => <th key={h.id} scope="col" className="w-16 px-2 py-1.5 text-center font-medium">{h.id}</th>)}
              </tr>
            </thead>
            <tbody>
              {evidence.map((e) => (
                <tr key={e.id} className="border-b border-line/60">
                  <th scope="row" className="max-w-xs px-2 py-1.5 text-left font-normal">
                    <Tip content={<span dir="auto">{e.text}</span>}>
                      <button type="button" className="line-clamp-2 text-left" dir="auto">{e.title}</button>
                    </Tip>
                    <span className="font-mono text-[10px] text-muted">{e.source_id ?? e.id.split(":")[0]}{e.reliability ? ` · ${e.reliability}` : ""}</span>
                  </th>
                  {hypotheses.map((h) => {
                    const found = cell(e.id, h.id);
                    const relation = (found?.relation ?? null) as Relation | null;
                    const next = NEXT[(NEXT.indexOf(relation) + 1) % NEXT.length];
                    const label = relation ? RELATION[relation].label : "non lue";
                    return (
                      <td key={h.id} className="px-1 py-1 text-center">
                        <Tip content={<span>{label}{found?.edited_by ? " · corrigée par l'analyste" : ""}{found?.reason ? ` · ${found.reason}` : ""}</span>}>
                          <button
                            type="button"
                            disabled={edit.isPending}
                            aria-label={`${h.id}, ${e.title} : ${label}. Changer`}
                            onClick={() => edit.mutate({ evidence_id: e.id, hypothesis_id: h.id, relation: next })}
                          >
                            <Badge tone={relation ? RELATION[relation].tone : "muted"} className={found?.edited_by ? "ring-1 ring-cyan" : relation ? "" : "opacity-60"}>
                              {relation ? RELATION[relation].sign : "?"}
                            </Badge>
                          </button>
                        </Tip>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-[11px] text-muted">
          + cohérente, − incohérente, 0 neutre, ? non lue. Cliquez une case pour la corriger. L&apos;hypothèse la plus solide est
          celle qui a le moins d&apos;incohérences ; ce classement n&apos;est pas une probabilité.
        </p>
      </div>
    </Panel>
  );
}
