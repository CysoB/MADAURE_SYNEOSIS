import { EpistemicBadge } from "@/components/ui/badges";
import { Badge, ExternalLink, Tip } from "@/components/ui/primitives";
import { RatingBadge } from "@/components/ui/rating";
import type { AnswerClaim, Citation } from "@/lib/api";
import { formatUtc } from "@/lib/format";

/** Collected content is always rendered as plain text (React escapes it): never as HTML. */
export function CitationChip({ citation, index }: { citation: Citation; index: number }) {
  return (
    <Tip
      content={
        <div className="space-y-1.5">
          <p className="font-medium text-fg">{citation.title}</p>
          <p className="font-mono text-[10px] text-muted">
            {citation.source_id} · fiabilité {citation.reliability} · publié{" "}
            {formatUtc(citation.published_at)}
          </p>
          {citation.excerpt && (
            <p className="line-clamp-6 border-l border-line-strong pl-2 text-muted">{citation.excerpt}</p>
          )}
        </div>
      }
    >
      <span className="inline-flex">
        <ExternalLink
          href={citation.url}
          className="rounded border border-cyan/40 bg-cyan/10 px-1 font-mono text-[10px] text-cyan no-underline"
        >
          [{index}]
        </ExternalLink>
      </span>
    </Tip>
  );
}

export function ClaimItem({ claim, number }: { claim: AnswerClaim; number: (chunkId: string) => number }) {
  return (
    <li className="space-y-1 rounded-lg border border-line bg-raised/60 px-2.5 py-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <EpistemicBadge status={claim.epistemic_status} />
        {claim.verdict && (
          <Badge tone={claim.verdict === "supported" ? "green" : claim.verdict === "unsupported" ? "red" : "amber"}>
            {claim.verdict}
          </Badge>
        )}
        <RatingBadge rating={claim.rating} />
        {claim.citations.map((c) => (
          <CitationChip key={c.chunk_id} citation={c} index={number(c.chunk_id)} />
        ))}
      </div>
      <p className="text-sm leading-relaxed text-fg" data-testid="claim-text">
        {claim.text}
      </p>
      {claim.note && <p className="text-[11px] text-amber">{claim.note}</p>}
    </li>
  );
}
