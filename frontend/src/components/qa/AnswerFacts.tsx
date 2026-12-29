"use client";

import { RotateCcw } from "lucide-react";

import { Badge, Button } from "@/components/ui/primitives";
import type { QAResponse } from "@/lib/api";
import { formatUtc } from "@/lib/format";

export const FLOW: Record<string, string> = {
  sql: "sans modèle : chiffre ou liste",
  state: "sans modèle : faits enregistrés",
  research: "recherche et synthèse",
  investigation: "enquête libre",
  country_profile: "profil de pays",
  timeline: "chronologie",
  actor: "fiche d’acteur",
  compare: "comparaison de deux pays",
  judgment: "jugement d’analyste",
  refused: "refusée",
  "before-v0.8": "avant la v0.8",
};

/** How the answer was made, how old its data is, and whether it comes from the cache. */
export function AnswerFacts({ response, onRecompute }: { response: QAResponse; onRecompute: () => void }) {
  return (
    <div className="space-y-1.5" data-testid="answer-facts">
      <div className="flex flex-wrap items-center gap-1.5">
        {response.flow && <Badge>{FLOW[response.flow] ?? response.flow}</Badge>}
        {response.degraded && <Badge tone="amber">sans synthèse : {response.degraded}</Badge>}
        {response.flow === "judgment" && <Badge tone="violet">jugement humain requis</Badge>}
        {response.cache && (
          <>
            <Badge tone="amber" title={response.cache === "semantic" ? "Réponse gardée d’une question équivalente" : "Réponse gardée de la même question"}>
              depuis le cache · calculé le {response.computed_at ? formatUtc(response.computed_at) : "date inconnue"}
            </Badge>
            <Button onClick={onRecompute}><RotateCcw className="size-3" /> Recalculer</Button>
          </>
        )}
      </div>
      {response.data_as_of && <p className="text-[11px] text-muted">Données à jour au {formatUtc(response.data_as_of)}.</p>}
    </div>
  );
}
