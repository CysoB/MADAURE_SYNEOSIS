"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, MapPin, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { CategoryBadge, ConfirmationBadge, EpistemicBadge } from "@/components/ui/badges";
import { ThreeDates } from "@/components/ui/dates";
import { Badge, Button, Empty, ExternalLink } from "@/components/ui/primitives";
import { RatingBadge } from "@/components/ui/rating";
import { API_BASE, api, unwrap } from "@/lib/api";
import { formatUtc } from "@/lib/format";
import { useUi } from "@/lib/store";
import { CATEGORIES, type Category, ENTITY_TYPES, category } from "@/lib/taxonomy";

const PRECISION: Record<string, string> = {
  maritime: "en mer",
  point: "point exact",
  city: "ville",
  admin1: "région",
  country: "pays (imprécis)",
};

const HISTORY: Record<string, string> = {
  created: "Création",
  claim_attached: "Assertion rattachée",
  confirmation_changed: "Confirmation modifiée",
  contradiction: "Contradiction détectée",
};

type Reading = {
  tones: { source_name: string; language: string | null; tone: string; score: number; claims: number }[];
  cross_category: { event_id: string; title: string; category: string }[];
  comparison?: { note: string; shared_entities: string[]; divergent_tones: boolean; arguments: string[] };
};

const TONE: Record<string, string> = {
  negative: "critique",
  positive: "favorable",
  mixed: "partagé",
  neutral: "neutre",
};

export function EventSheet({ id, onClose }: { id: string; onClose: () => void }) {
  const locale = useUi((s) => s.locale);
  const { data: ev, isLoading, error } = useQuery({
    queryKey: ["event", id],
    queryFn: () => unwrap(api.GET("/events/{event_id}", { params: { path: { event_id: id } } })),
  });
  const reading = useQuery({
    queryKey: ["reading", id],
    queryFn: async (): Promise<Reading> => {
      const response = await fetch(`${API_BASE}/events/${id}/reading`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json();
    },
  });

  return (
    <aside className="panel flex h-full min-h-0 flex-col border-line-strong bg-surface-solid/92" aria-label="Fiche d'événement">
      <header className="flex items-start gap-2 border-b border-line px-3 py-2.5">
        <div className="min-w-0 flex-1 space-y-1">
          {ev && (
            <div className="flex flex-wrap items-center gap-1.5">
              <CategoryBadge value={ev.category} />
              {ev.category_status && <Badge tone={ev.category_status === "validated" ? "green" : "muted"}>{CATEGORY_STATUS[ev.category_status] ?? ev.category_status}</Badge>}
              {ev.plover_type && <Badge title="Type selon l'ontologie PLOVER">PLOVER {ev.plover_type}</Badge>}
              {ev.acled_type && <Badge title="Correspondance avec les types ACLED">ACLED {ev.acled_type}</Badge>}
              <ConfirmationBadge level={ev.confirmation_level} origins={ev.independent_origins} />
              <EpistemicBadge status={ev.epistemic_status} />
              {ev.contradiction_count > 0 && (
                <Badge tone="red">
                  <AlertTriangle className="size-3" /> {ev.contradiction_count} contradiction(s)
                </Badge>
              )}
            </div>
          )}
          <h2 className="text-sm leading-snug font-medium">{ev?.title ?? "Chargement…"}</h2>
        </div>
        <Button tone="ghost" onClick={onClose} aria-label="Fermer la fiche">
          <X className="size-4" />
        </Button>
      </header>
      {error && <Empty>Événement introuvable.</Empty>}
      {isLoading && <Empty>Chargement…</Empty>}
      {ev && (
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-3 py-3 text-sm">
          {ev.description && ev.description !== ev.title && <p className="text-muted">{ev.description}</p>}
          <div className="flex items-center gap-1.5 text-xs text-muted">
            <MapPin className="size-3.5 text-cyan" />
            {ev.place_name ?? ev.country_code ?? "lieu inconnu"}
            {ev.precision && <Badge>{PRECISION[ev.precision] ?? ev.precision}</Badge>}
            {ev.lat !== null && ev.lon !== null && (
              <span className="font-mono text-[10px] text-faint">
                {ev.lat?.toFixed(2)}, {ev.lon?.toFixed(2)}
              </span>
            )}
          </div>
          <CategoryDecision key={ev.category} id={id} current={ev.category} status={ev.category_status ?? null} />
          <ThreeDates
            dates={{ event_time: ev.event_time, published_at: ev.first_reported_at, collected_at: ev.created_at }}
          />
          <p className="font-mono text-[11px] text-faint">Détection {formatUtc(ev.created_at)} · dernière mise à jour {formatUtc(ev.updated_at)}</p>

          <section className="space-y-1.5">
            <h3 className="text-[11px] tracking-wide text-muted uppercase">
              Sources par origine · {ev.independent_origins} indépendante(s), {ev.publishers_count} éditeur(s)
            </h3>
            {ev.sources.map((group, i) => (
              <div key={group.origin_cluster_id} className="rounded-lg border border-line p-2">
                <p className="mb-1 font-mono text-[10px] text-faint">
                  origine {i + 1}
                  {group.documents.length > 1 && ` · ${group.documents.length} reprises`}
                  {group.documents[0]?.wire_agency && ` · dépêche ${group.documents[0].wire_agency}`}
                </p>
                <ul className="space-y-1">
                  {group.documents.map((d) => (
                    <li key={d.id} className="text-xs">
                      <ExternalLink href={d.url}>{d.title}</ExternalLink>
                      <TranslationLine documentId={d.id} language={d.language} locale={locale} />
                      <span className="ml-1 font-mono text-[10px] text-faint">
                        {d.source_name} · {d.reliability} · {formatUtc(d.published_at)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </section>

          {ev.contradictions.length > 0 && (
            <section className="space-y-1.5">
              <h3 className="text-[11px] tracking-wide text-red uppercase">Contradictions</h3>
              {ev.contradictions.map((c) => (
                <div key={`${c.claim_a_id}-${c.claim_b_id}`} className="rounded-lg border border-red/40 bg-red/5 p-2 text-xs">
                  <p>« {c.text_a} »</p>
                  <p className="my-1 font-mono text-[10px] text-red">contredit (score {c.score.toFixed(2)})</p>
                  <p>« {c.text_b} »</p>
                </div>
              ))}
            </section>
          )}

          {reading.data && (reading.data.tones.length > 0 || reading.data.cross_category.length > 0) && (
            <section className="space-y-1.5">
              <h3 className="text-[11px] tracking-wide text-muted uppercase">Lecture des sources · inférence lexicale</h3>
              {reading.data.tones.map((row) => (
                <p key={row.source_name} className="text-xs">
                  {row.source_name}
                  <span className="text-faint"> · {row.language ?? "?"} · </span>
                  <span className="text-cyan">{TONE[row.tone] ?? row.tone}</span>
                  <span className="font-mono text-[10px] text-faint"> {row.score.toFixed(2)} · {row.claims} assertion(s)</span>
                </p>
              ))}
              {reading.data.comparison && (
                <p className="text-[11px] text-faint">
                  {reading.data.comparison.note}
                  {reading.data.comparison.divergent_tones ? " Les sources n'ont pas le même ton." : ""}
                  {reading.data.comparison.arguments.length > 0
                    ? ` Arguments cités : ${reading.data.comparison.arguments.slice(0, 3).join(" · ")}`
                    : ""}
                </p>
              )}
              <Link href={`/correlations?event=${id}`} className="block text-xs text-cyan hover:underline">
                Voir les corrélations de cet événement
              </Link>
              <Link href={`/coverage?event=${id}`} className="block text-xs text-cyan hover:underline">
                Comparer la couverture par les sources
              </Link>
              {reading.data.cross_category.map((link) => (
                <Link key={link.event_id} href={`/events?event=${link.event_id}`} className="block text-xs text-cyan hover:underline">
                  {category(link.category).label} · {link.title}
                </Link>
              ))}
            </section>
          )}

          {ev.entities.length > 0 && (
            <section className="space-y-1.5">
              <h3 className="text-[11px] tracking-wide text-muted uppercase">Entités</h3>
              <div className="flex flex-wrap gap-1.5">
                {ev.entities.map((e) => (
                  <Link
                    key={e.id}
                    href={`/graph?entity=${e.id}`}
                    className="inline-flex items-center gap-1.5 rounded-md border border-line px-2 py-0.5 text-xs hover:border-line-strong"
                  >
                    <span className="size-1.5 rounded-full" style={{ background: ENTITY_TYPES[e.type]?.color ?? "#94A3B8" }} />
                    {e.name}
                    {e.qid && <span className="font-mono text-[10px] text-faint">{e.qid}</span>}
                  </Link>
                ))}
              </div>
            </section>
          )}

          <section className="space-y-1.5">
            <h3 className="text-[11px] tracking-wide text-muted uppercase">Assertions citées</h3>
            <ul className="space-y-1.5">
              {ev.claims.map((c) => (
                <li key={c.id} className="rounded-lg border border-line bg-raised/50 p-2">
                  <div className="mb-1 flex flex-wrap items-center gap-1.5">
                    <EpistemicBadge status={c.epistemic_status} />
                    <RatingBadge rating={c.rating} />
                    {c.tainted && <Badge tone="amber">contenu collecté</Badge>}
                    <span className="font-mono text-[10px] text-faint">
                      {c.source_id} · {formatUtc(c.published_at)}
                    </span>
                  </div>
                  <p className="text-xs" data-testid="claim-text">{c.text}</p>
                  {c.quote && (
                    <blockquote className="mt-1 border-l border-line-strong pl-2 text-[11px] text-muted">
                      « {c.quote} » — <ExternalLink href={c.url}>source</ExternalLink>
                    </blockquote>
                  )}
                </li>
              ))}
            </ul>
          </section>

          <section className="space-y-1">
            <h3 className="text-[11px] tracking-wide text-muted uppercase">Historique</h3>
            <ol className="space-y-0.5 border-l border-line pl-3">
              {ev.history.map((h, i) => (
                <li key={i} className="text-[11px]">
                  <span className="font-mono text-faint">{formatUtc(h.at)}</span>{" "}
                  <span className="text-muted">{HISTORY[h.kind] ?? h.kind}</span>
                </li>
              ))}
            </ol>
          </section>
        </div>
      )}
    </aside>
  );
}

const CATEGORY_STATUS: Record<string, string> = {
  validated: "catégorie validée",
  automatic: "catégorie automatique",
  uncertain: "catégorie incertaine",
};

/** The analyst's word: it is final for this event and becomes a training or bench label. */
function CategoryDecision({ id, current, status }: { id: string; current: string; status: string | null }) {
  const client = useQueryClient();
  const [choice, setChoice] = useState<Category>(current as Category);
  const decide = useMutation({
    mutationFn: (value: Category | null) =>
      unwrap(api.POST("/events/{event_id}/category", { params: { path: { event_id: id } }, body: { category: value } })),
    onSuccess: (_, value) => {
      toast.success(value ? `Catégorie corrigée : ${category(value).label}` : "Catégorie validée");
      for (const key of ["event", "events", "map-events", "cc-map"]) void client.invalidateQueries({ queryKey: [key] });
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <div className="flex flex-wrap items-center gap-1.5 rounded border border-line p-2 text-xs" data-testid="category-decision">
      <Button disabled={decide.isPending || status === "validated"} onClick={() => decide.mutate(null)}>Valider la catégorie</Button>
      <select
        aria-label="Nouvelle catégorie"
        value={choice}
        onChange={(e) => setChoice(e.target.value as Category)}
        className="rounded border border-line bg-raised px-2 py-1"
      >
        {Object.entries(CATEGORIES).map(([key, c]) => <option key={key} value={key}>{c.label}</option>)}
      </select>
      <Button disabled={decide.isPending || choice === current} onClick={() => decide.mutate(choice)}>Corriger la catégorie</Button>
    </div>
  );
}

function TranslationLine({ documentId, language, locale }: { documentId: string; language: string | null; locale: "fr" | "en" }) {
  const client = useQueryClient();
  const [shown, setShown] = useState<{ title: string; summary: string } | null>(null);
  const same = (language ?? "").toLowerCase().startsWith(locale);
  const translate = useMutation({
    mutationFn: async () => {
      const response = await fetch(`${API_BASE}/documents/${documentId}/translate?lang=${locale}`, { method: "POST" });
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<{ title: string; summary: string; translated: boolean }>;
    },
    onSuccess: (data) => {
      setShown({ title: data.title, summary: data.summary });
      void client.invalidateQueries({ queryKey: ["event"] });
    },
  });
  if (same) return null;
  return (
    <span className="mt-0.5 block">
      <button type="button" className="text-[10px] text-cyan" onClick={() => translate.mutate()} disabled={translate.isPending}>
        {translate.isPending ? "Traduction…" : `Traduire en ${locale === "fr" ? "français" : "anglais"}`}
      </button>
      {shown && (
        <span className="mt-0.5 block text-[11px] text-muted">
          {shown.title}
          {shown.summary ? ` — ${shown.summary}` : ""}
        </span>
      )}
      {translate.isError && <span className="block text-[10px] text-amber">Traduction indisponible. Le titre original est conservé.</span>}
    </span>
  );
}
