import type { Schemas } from "@/lib/api";

import { Badge, Tip, type Tone } from "./primitives";

export type Rating = Schemas["ClaimRating"];

const SOURCE: Record<string, string> = {
  A: "totalement fiable",
  B: "habituellement fiable",
  C: "assez fiable",
  D: "pas habituellement fiable",
  E: "non fiable",
  F: "fiabilité impossible à juger",
};
const INFORMATION: Record<number, string> = {
  1: "confirmée par d'autres origines",
  2: "probablement vraie",
  3: "peut-être vraie",
  4: "douteuse",
  5: "improbable",
  6: "impossible à juger",
};
const CONFIDENCE_TONE: Record<Rating["confidence"], Tone> = { faible: "amber", moyenne: "cyan", élevée: "green" };

/** Admiralty code: the letter rates the source, the figure rates the information. */
export function RatingBadge({ rating }: { rating: Rating | null | undefined }) {
  if (!rating) return <Badge title="Assertion produite avant la cotation des sources">non cotée</Badge>;
  const code = `${rating.source_reliability}${rating.credibility}`;
  return (
    <Tip
      content={
        <div className="space-y-1">
          <p><b className="font-mono">{rating.source_reliability}</b> · source : {SOURCE[rating.source_reliability] ?? "inconnue"}</p>
          <p><b className="font-mono">{rating.credibility}</b> · information : {INFORMATION[rating.credibility]}</p>
          <p className="text-muted">{rating.credibility_reason}</p>
          <p className="text-muted">Les deux notes sont indépendantes : une source fiable peut relayer une information fausse.</p>
        </div>
      }
    >
      <button type="button" className="rounded-md focus-visible:outline-2 focus-visible:outline-cyan" aria-label={`Cotation ${code}`} data-testid="rating">
        <Badge tone={rating.credibility <= 2 ? "green" : rating.credibility === 6 ? "muted" : "amber"}>{code}</Badge>
      </button>
    </Tip>
  );
}

/** Quality of the evidence, never the probability of the statement. */
export function ConfidenceBadge({ level, reason }: { level: Rating["confidence"] | null | undefined; reason?: string | null }) {
  if (!level) return null;
  return (
    <Tip content={<span>Confiance dans les preuves, à ne pas lire comme une probabilité. {reason}</span>}>
      <button type="button" className="rounded-md focus-visible:outline-2 focus-visible:outline-cyan">
        <Badge tone={CONFIDENCE_TONE[level]}>confiance {level}</Badge>
      </button>
    </Tip>
  );
}
