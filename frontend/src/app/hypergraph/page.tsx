"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { API_BASE } from "@/lib/api";
import { ENTITY_TYPES, category } from "@/lib/taxonomy";

type Member = {
  id: string;
  name: string;
  type: string;
  country: string | null;
  home: string | null;
  role: string;
  role_confidence: number | null;
  role_justification: string | null;
  role_claim_id: string | null;
  role_quote: string | null;
};
type Edge = {
  id: string;
  event_id: string;
  title: string;
  interaction_type: string;
  type_basis: string | null;
  type_reading: string | null;
  category: string | null;
  country: string | null;
  confidence: number;
  valid_from: string | null;
  story_id: string;
  members: Member[];
  document_ids: string[];
  evidence: { claim_id: string; document_id: string; quote: string; predicate: string | null }[];
  reading: string | null;
  noisy: boolean;
};
type Group = {
  kind: string;
  members: string[];
  member_names: string[];
  central_names: string[];
  centrality_note: string;
  reading: string;
  hyperedge_count: number;
  event_count: number;
  story_count: number;
  document_count: number;
  independent_sources: number;
  independent_origins: number;
  duplicate_documents: number;
  categories: { category: string; count: number }[];
  period_from: string | null;
  period_to: string | null;
  frequency: string;
  confidence: number;
  event_ids: string[];
  not_a_faction: boolean;
};
type Change = {
  label: string;
  kind?: string;
  change?: string;
  story_count?: number;
  before_stories?: number;
  after_stories?: number;
  members: { id: string; name: string }[];
  members_added?: { id: string; name: string }[];
  members_removed?: { id: string; name: string }[];
  parts?: string[];
};
type Compare = {
  note: string;
  appeared: { title: string; event_id: string }[];
  disappeared: { title: string; event_id: string }[];
  strengthened: { title: string }[];
  weakened: { title: string }[];
  members_added: { id: string; name: string }[];
  members_removed: { id: string; name: string }[];
  left_documents: number;
  right_documents: number;
  group_changes: {
    formed: Change[];
    possible_coverage: Change[];
    disappeared: Change[];
    apparent_disappearance: Change[];
    strengthened: Change[];
    weakened: Change[];
    fragmented: Change[];
    composition: Change[];
    coverage_caution: boolean;
  };
  role_changes: { id: string; name: string; from: string; to: string; claim_id: string | null; reading: string }[];
  rising: { id: string; name: string; before: number; after: number }[];
};
type Payload = {
  note: string;
  edges: Edge[];
  groups: Group[];
  group_reason: string;
  bridges: { id: string; name: string }[];
  members_in_several_groups: { id: string; name: string }[];
  frequent_actors: { id: string; name: string; hyperedges: number }[];
  centrality_note: string;
  structural_hypotheses: { id: string; kind: string; method: string; members: string[]; member_ids: string[]; reading: string }[];
  country_links: CountryLink[];
  entity_links: EntityLink[];
  limits: string[];
};
type CountryLink = {
  a: string;
  b: string;
  label: string;
  tone: string;
  interaction_types: string[];
  stances: string[];
  hyperedge_ids: string[];
  titles: string[];
  story_count: number;
  reading: string;
};
type EntityLink = {
  source: string;
  target: string;
  source_name: string;
  target_name: string;
  source_country: string | null;
  target_country: string | null;
  stance: string;
  label: string;
  confidence: number | null;
  quote: string;
  claim_id: string | null;
  reading: string;
};

const KIND: Record<string, string> = {
  recurrent_interaction: "Interaction répétée",
  repeated_cooccurrence: "Cooccurrence répétée",
  media_reprint: "Reprise du même événement",
  diplomatic: "Diplomatique",
  military: "Militaire",
  economic: "Économique",
  institutional: "Institutionnelle",
  commercial: "Commerciale",
  cooperation: "Coopération",
  negotiation: "Négociation",
  agreement: "Accord",
  incident: "Incident",
  sanction: "Sanction",
  undetermined: "Type indéterminé",
  collective: "Interaction collective",
  sport: "Sport",
  social: "Sociale",
  health: "Sanitaire",
};
const ROLE: Record<string, string> = {
  principal: "Acteur principal",
  organizer: "Organisateur",
  participant: "Participant",
  institution: "Institution concernée",
  party: "Partie impliquée",
  mediator: "Médiateur",
  target: "Cible",
  observer: "Observateur",
  mentioned: "Mentionnée",
  undetermined: "Rôle indéterminé",
  cité: "Cité",
};
const SPECIFIC = new Set(Object.keys(ROLE).filter((key) => key !== "mentioned" && key !== "undetermined" && key !== "cité"));
const VIEWS = [
  ["global", "Ensemble"],
  ["community", "Groupe"],
  ["time", "Temps"],
  ["pivots", "Pivots"],
  ["detail", "Détail"],
] as const;

function color(type: string) {
  return ENTITY_TYPES[type]?.color ?? "#94A3B8";
}

function roleLabel(role: string) {
  return ROLE[role] ?? role;
}

function Ring({ edge }: { edge: Edge }) {
  const shown = edge.members.slice(0, 12);
  const specific = edge.members.filter((member) => SPECIFIC.has(member.role)).length;
  return (
    <div className="relative mx-auto h-[360px] w-full max-w-[560px]">
      <div className="absolute top-1/2 left-1/2 z-10 w-48 -translate-x-1/2 -translate-y-1/2 rounded-full border border-cyan/50 bg-surface px-3 py-3 text-center">
        <p className="line-clamp-4 text-xs">{edge.title}</p>
        <p className="mt-1 text-[11px] text-faint">
          {edge.members.length} entités · {specific} rôle{specific > 1 ? "s" : ""} justifié{specific > 1 ? "s" : ""}
        </p>
      </div>
      {shown.map((member, index) => {
        const angle = (Math.PI * 2 * index) / shown.length - Math.PI / 2;
        const left = 50 + 40 * Math.cos(angle);
        const top = 50 + 38 * Math.sin(angle);
        return (
          <Link
            key={member.id}
            href={`/graph?entity=${member.id}`}
            title={`${member.name} · ${roleLabel(member.role)}`}
            className="absolute z-20 w-32 -translate-x-1/2 -translate-y-1/2 rounded-md border bg-surface px-2 py-1 text-center text-[11px] leading-snug hover:border-cyan"
            style={{ left: `${left}%`, top: `${top}%`, borderColor: color(member.type) }}
          >
            <span className="line-clamp-2">{member.name}</span>
            {SPECIFIC.has(member.role) && <span className="mt-0.5 block truncate text-[10px] text-cyan">{roleLabel(member.role)}</span>}
          </Link>
        );
      })}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-1 gap-0.5 sm:grid-cols-[11rem_minmax(0,1fr)] sm:gap-2">
      <dt className="text-faint">{label}</dt>
      <dd className="min-w-0">{value}</dd>
    </div>
  );
}

export default function Page() {
  const client = useQueryClient();
  const [view, setView] = useState<(typeof VIEWS)[number][0]>("global");
  const [country, setCountry] = useState("");
  const [pickedCategory, setPickedCategory] = useState("");
  const [interaction, setInteraction] = useState("");
  const [entityType, setEntityType] = useState("");
  const [from, setFrom] = useState("2026-09-01");
  const [to, setTo] = useState("");
  const [reliableOnly, setReliableOnly] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [groupIndex, setGroupIndex] = useState<number | null>(null);
  const [aFrom, setAFrom] = useState("2026-09-01");
  const [aTo, setATo] = useState("2026-11-15");
  const [bFrom, setBFrom] = useState("2026-11-15");
  const [bTo, setBTo] = useState("2026-12-14");
  const data = useQuery({
    queryKey: ["hypergraph", country, pickedCategory, interaction, entityType, reliableOnly, from, to],
    queryFn: async () => {
      const query = new URLSearchParams();
      if (country) query.set("country", country);
      if (pickedCategory) query.set("category", pickedCategory);
      if (interaction) query.set("interaction_type", interaction);
      if (entityType) query.set("entity_type", entityType);
      if (from) query.set("date_from", `${from}T00:00:00Z`);
      if (to) query.set("date_to", `${to}T23:59:59Z`);
      if (reliableOnly) query.set("min_confidence", "0.5");
      const response = await fetch(`${API_BASE}/hypergraph?${query}`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<Payload>;
    },
  });
  const compare = useQuery({
    queryKey: ["hypergraph-compare", aFrom, aTo, bFrom, bTo],
    queryFn: async () => {
      const query = new URLSearchParams({
        a_from: `${aFrom}T00:00:00Z`,
        a_to: `${aTo}T23:59:59Z`,
        b_from: `${bFrom}T00:00:00Z`,
        b_to: `${bTo}T23:59:59Z`,
      });
      const response = await fetch(`${API_BASE}/hypergraph/compare?${query}`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<Compare>;
    },
  });
  const rebuild = useMutation({
    mutationFn: async () => {
      const response = await fetch(`${API_BASE}/hypergraph/rebuild`, { method: "POST" });
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<{ written: number; closed: number }>;
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["hypergraph"] });
      void client.invalidateQueries({ queryKey: ["hypergraph-compare"] });
    },
  });
  const payload = data.data;
  const edge = useMemo(
    () => (payload?.edges ?? []).find((item) => item.id === selected) ?? payload?.edges?.[0],
    [payload, selected],
  );
  const group = groupIndex !== null ? payload?.groups?.[groupIndex] : payload?.groups?.[0];
  const openEdge = (id: string) => {
    setSelected(id);
    setView("detail");
  };
  const openGroup = (index: number) => {
    setGroupIndex(index);
    setView("community");
  };
  return (
    <div className="h-full space-y-3 overflow-y-auto p-3">
      <div className="flex flex-wrap gap-1">
        {VIEWS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setView(id)}
            className={`rounded border px-2 py-1 text-xs ${view === id ? "border-cyan text-cyan" : "border-line text-muted"}`}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-end gap-2 text-xs">
        <input value={country} onChange={(event) => setCountry(event.target.value.toUpperCase())} placeholder="Pays ISO2" aria-label="Pays" className="w-24 rounded border border-line bg-raised px-2 py-1" />
        <select value={pickedCategory} onChange={(event) => setPickedCategory(event.target.value)} aria-label="Catégorie" className="rounded border border-line bg-raised px-2 py-1">
          <option value="">Toutes les catégories</option>
          <option value="diplomacy">Diplomatie</option>
          <option value="political_violence">Conflits</option>
          <option value="defense">Défense</option>
          <option value="economy">Économie</option>
          <option value="domestic_politics">Politique</option>
          <option value="sport">Sport</option>
          <option value="health">Santé</option>
          <option value="other">Autre</option>
        </select>
        <select value={interaction} onChange={(event) => setInteraction(event.target.value)} aria-label="Type d'interaction" className="max-w-full rounded border border-line bg-raised px-2 py-1">
          <option value="">Tous les types</option>
          {["diplomatic", "military", "economic", "institutional", "commercial", "cooperation", "negotiation", "agreement", "incident", "sanction", "undetermined"].map((item) => (
            <option key={item} value={item}>{KIND[item]}</option>
          ))}
        </select>
        <select value={entityType} onChange={(event) => setEntityType(event.target.value)} aria-label="Type d'entité" className="rounded border border-line bg-raised px-2 py-1">
          <option value="">Tous les types</option>
          <option value="person">Personnes</option>
          <option value="organization">Organisations</option>
          <option value="place">Pays et lieux</option>
          <option value="armed_group">Groupes armés</option>
          <option value="facility">Infrastructures</option>
        </select>
        <label className="flex items-center gap-1">Du <input type="date" value={from} onChange={(event) => setFrom(event.target.value)} aria-label="Début" className="rounded border border-line bg-raised px-2 py-1" /></label>
        <label className="flex items-center gap-1">au <input type="date" value={to} onChange={(event) => setTo(event.target.value)} aria-label="Fin" className="rounded border border-line bg-raised px-2 py-1" /></label>
        <label className="flex items-center gap-1">
          <input type="checkbox" checked={reliableOnly} onChange={(event) => setReliableOnly(event.target.checked)} />
          Masquer les interactions peu fiables
        </label>
        <Button onClick={() => rebuild.mutate()} disabled={rebuild.isPending}>Actualiser depuis les assertions</Button>
        <Link href="/graph" className="text-cyan">Graphe binaire</Link>
        <Link href="/alerts" className="text-cyan">Alertes</Link>
      </div>
      <p className="max-w-4xl text-xs text-muted">{payload?.note}</p>
      {(payload?.limits ?? []).map((item) => <p key={item} className="max-w-4xl text-xs text-amber">{item}</p>)}
      {data.isLoading && <Empty>Lecture des interactions collectives…</Empty>}

      {view === "global" && (
        <div className="space-y-3">
          <CountryField
            edges={payload?.edges ?? []}
            countryLinks={payload?.country_links ?? []}
            entityLinks={payload?.entity_links ?? []}
            onPick={openEdge}
          />
          <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_320px]">
            <EdgeList edges={payload?.edges ?? []} ready={data.isSuccess} current={edge?.id} onPick={openEdge} />
            <GroupColumn groups={payload?.groups ?? []} reason={payload?.group_reason} bridges={payload?.bridges ?? []} hypotheses={payload?.structural_hypotheses ?? []} onPick={openGroup} />
          </div>
        </div>
      )}

      {view === "community" && (
        <div className="grid gap-3 lg:grid-cols-[280px_minmax(0,1fr)]">
          <Panel title="Groupes hypothétiques" className="max-h-[720px]">
            <ul className="max-h-[660px] space-y-1 overflow-y-auto p-2 text-xs">
              {data.isSuccess && (payload?.groups ?? []).length === 0 && <Empty>{payload?.group_reason || "Aucun groupe."}</Empty>}
              {(payload?.groups ?? []).map((item, index) => (
                <li key={item.members.join("-")}>
                  <button type="button" onClick={() => openGroup(index)} className={`w-full rounded border px-2 py-1.5 text-left ${group?.members.join("-") === item.members.join("-") ? "border-cyan" : "border-line"}`}>
                    <Badge tone={item.kind === "media_reprint" ? "amber" : "muted"}>{KIND[item.kind] ?? item.kind}</Badge>
                    <span className="mt-1 line-clamp-3 block">{item.member_names.slice(0, 6).join(", ")}</span>
                  </button>
                </li>
              ))}
            </ul>
          </Panel>
          <Panel title="Lecture du groupe">
            {!group && <Empty>Choisissez un groupe. Ce n&apos;est pas une faction.</Empty>}
            {group && (
              <div className="space-y-3 p-3 text-xs">
                <Badge tone="amber">{KIND[group.kind] ?? group.kind}</Badge>
                <p className="max-w-3xl text-muted">{group.reading}</p>
                <dl className="space-y-1">
                  <Stat label="Membres" value={String(group.member_names.length)} />
                  <Stat label="Hyperarêtes" value={String(group.hyperedge_count)} />
                  <Stat label="Événements" value={String(group.event_count)} />
                  <Stat label="Couvertures distinctes" value={String(group.story_count)} />
                  <Stat label="Documents" value={String(group.document_count)} />
                  <Stat label="Sources" value={String(group.independent_sources)} />
                  <Stat label="Origines distinctes" value={String(group.independent_origins)} />
                  <Stat label="Reprises documentaires" value={String(group.duplicate_documents)} />
                  <Stat label="Catégories" value={group.categories.map((item) => `${category(item.category).label} (${item.count})`).join(", ") || "aucune"} />
                  <Stat label="Période" value={group.period_from ? `${group.period_from.slice(0, 10)} → ${(group.period_to ?? group.period_from).slice(0, 10)}` : "date inconnue"} />
                  <Stat label="Fréquence" value={group.frequency} />
                  <Stat label="Confiance médiane" value={group.confidence.toFixed(2)} />
                </dl>
                <p className="text-faint">{group.centrality_note} Les plus souvent co-cités : {group.central_names.join(", ") || "non distingués"}.</p>
                <p className="text-faint">La composition entre deux périodes se lit dans la vue Temps.</p>
                <ul className="flex flex-wrap gap-2">
                  {group.members.map((id, index) => (
                    <li key={id}><Link className="text-cyan" href={`/graph?entity=${id}`}>{group.member_names[index]}</Link></li>
                  ))}
                </ul>
                <ul className="space-y-1">
                  {group.event_ids.map((id) => {
                    const related = payload?.edges.find((item) => item.event_id === id);
                    return <li key={id}><Link className="text-cyan" href={`/events?event=${id}`}>{related?.title ?? "Événement"}</Link></li>;
                  })}
                </ul>
              </div>
            )}
          </Panel>
        </div>
      )}

      {view === "time" && (
        <Panel title="Deux périodes">
          <div className="space-y-3 p-3 text-xs">
            <div className="flex flex-wrap items-end gap-2">
              <label>Première du <input type="date" value={aFrom} onChange={(event) => setAFrom(event.target.value)} aria-label="Début première période" className="ml-1 rounded border border-line bg-raised px-2 py-1" /></label>
              <label>au <input type="date" value={aTo} onChange={(event) => setATo(event.target.value)} aria-label="Fin première période" className="ml-1 rounded border border-line bg-raised px-2 py-1" /></label>
              <label>Seconde du <input type="date" value={bFrom} onChange={(event) => setBFrom(event.target.value)} aria-label="Début seconde période" className="ml-1 rounded border border-line bg-raised px-2 py-1" /></label>
              <label>au <input type="date" value={bTo} onChange={(event) => setBTo(event.target.value)} aria-label="Fin seconde période" className="ml-1 rounded border border-line bg-raised px-2 py-1" /></label>
            </div>
            <p className="max-w-3xl text-muted">{compare.data?.note}</p>
            <p className="text-faint">Documents : {compare.data?.left_documents ?? "—"} puis {compare.data?.right_documents ?? "—"}.</p>
            <div className="grid gap-3 md:grid-cols-2">
              <ChangeList title="Groupes formés" items={compare.data?.group_changes.formed ?? []} empty="Aucun groupe nouveau hors effet de couverture." />
              <ChangeList title="Possiblement dus à la couverture" items={compare.data?.group_changes.possible_coverage ?? []} empty="Le volume documentaire n'explique pas à lui seul un groupe nouveau." />
              <ChangeList title="Interactions renforcées" items={compare.data?.group_changes.strengthened ?? []} empty="Aucune hausse du nombre de couvertures distinctes." />
              <ChangeList title="Interactions en baisse" items={compare.data?.group_changes.weakened ?? []} empty="Aucune baisse du nombre de couvertures distinctes." />
              <ChangeList title="Fragmentation" items={compare.data?.group_changes.fragmented ?? []} empty="Aucun groupe ne se divise entre les deux périodes." />
              <ChangeList title="Disparition" items={compare.data?.group_changes.disappeared ?? []} empty="Aucun groupe ne disparaît hors manque de couverture." />
              <ChangeList title="Disparition apparente" items={compare.data?.group_changes.apparent_disappearance ?? []} empty="Le volume documentaire n'explique pas une absence." />
              <ChangeList title="Composition" items={compare.data?.group_changes.composition ?? []} empty="Aucun membre n'entre ou ne sort d'un groupe suivi." />
            </div>
            <section>
              <h2 className="mb-1 text-sm">Hyperarêtes limitées à la seconde période</h2>
              {(compare.data?.appeared ?? []).map((item) => <p key={item.event_id}><Link className="text-cyan" href={`/events?event=${item.event_id}`}>{item.title}</Link></p>)}
              {(compare.data?.appeared ?? []).length === 0 && <Empty>Aucune.</Empty>}
            </section>
          </div>
        </Panel>
      )}

      {view === "pivots" && (
        <div className="grid gap-3 lg:grid-cols-2">
          <Panel title="Présents dans plusieurs groupes">
            <p className="px-3 pt-2 text-xs text-muted">Les communautés structurelles sont disjointes. Une entité n&apos;y figure deux fois que si deux hypothèses la reprennent vraiment.</p>
            <NameList items={payload?.members_in_several_groups ?? []} empty="Aucune entité n'appartient à deux groupes hypothétiques." />
          </Panel>
          <Panel title="Relient des groupes distincts">
            <NameList items={payload?.bridges ?? []} empty="Aucune hyperarête ne touche deux groupes à la fois." />
          </Panel>
          <Panel title="Plus souvent cités">
            <p className="px-3 pt-2 text-xs text-muted">{payload?.centrality_note}</p>
            <ul className="space-y-1 p-3 text-xs">
              {(payload?.frequent_actors ?? []).map((item) => (
                <li key={item.id}><Link className="text-cyan" href={`/graph?entity=${item.id}`}>{item.name}</Link> · {item.hyperedges} hyperarêtes</li>
              ))}
              {(payload?.frequent_actors ?? []).length === 0 && <Empty>Aucune entité ne revient dans deux hyperarêtes.</Empty>}
            </ul>
          </Panel>
          <Panel title="Interactions en hausse">
            <p className="px-3 pt-2 text-xs text-muted">{compare.data?.note}</p>
            <ul className="space-y-1 p-3 text-xs">
              {(compare.data?.rising ?? []).map((item) => (
                <li key={item.id}><Link className="text-cyan" href={`/graph?entity=${item.id}`}>{item.name}</Link> · {item.before} puis {item.after} couvertures</li>
              ))}
              {(compare.data?.rising ?? []).length === 0 && <Empty>Aucune entité n&apos;a plus de couvertures distinctes dans la seconde période.</Empty>}
            </ul>
          </Panel>
          <Panel title="Changements de rôle documentés" className="lg:col-span-2">
            <ul className="space-y-2 p-3 text-xs">
              {(compare.data?.role_changes ?? []).map((item) => (
                <li key={item.id}>
                  <Link className="text-cyan" href={`/graph?entity=${item.id}`}>{item.name}</Link>
                  {" · "}{roleLabel(item.from)} → {roleLabel(item.to)}
                  <p className="text-faint">{item.reading}</p>
                </li>
              ))}
              {(compare.data?.role_changes ?? []).length === 0 && <Empty>Aucun rôle explicite ne change entre les deux périodes. Une mention qui devient un rôle n&apos;est pas comptée comme un changement.</Empty>}
            </ul>
          </Panel>
        </div>
      )}

      {view === "detail" && (
        <div className="grid gap-3 xl:grid-cols-[280px_minmax(0,1fr)]">
          <EdgeList edges={payload?.edges ?? []} ready={data.isSuccess} current={edge?.id} onPick={openEdge} />
          <Detail edge={edge} />
        </div>
      )}
    </div>
  );
}

const LINK_COLOR: Record<string, string> = {
  tension: "#F43F5E",
  rapprochement: "#34D399",
  echange: "#FBBF24",
  citation: "#64748B",
};
const STANCE_COLOR: Record<string, string> = {
  ally: "#34D399",
  partner: "#34D399",
  rival: "#FBBF24",
  hostile: "#F43F5E",
  conflict: "#F43F5E",
  neutral: "#94A3B8",
};

function countryName(code: string) {
  if (code === "—") return "Sans pays";
  try {
    return new Intl.DisplayNames(["fr"], { type: "region" }).of(code) ?? code;
  } catch {
    return code;
  }
}

function CountryField({
  edges,
  countryLinks,
  entityLinks,
  onPick,
}: {
  edges: Edge[];
  countryLinks: CountryLink[];
  entityLinks: EntityLink[];
  onPick: (id: string) => void;
}) {
  const [picked, setPicked] = useState<string | null>(null);
  const countries = new Map<string, { edges: Edge[]; members: Member[] }>();
  for (const edge of edges) {
    for (const member of edge.members) {
      const key = member.home || edge.country || "—";
      const bucket = countries.get(key) ?? { edges: [], members: [] };
      if (!bucket.edges.some((item) => item.id === edge.id)) bucket.edges.push(edge);
      if (!bucket.members.some((item) => item.id === member.id)) bucket.members.push(member);
      countries.set(key, bucket);
    }
    if (edge.members.length === 0) {
      const key = edge.country || "—";
      const bucket = countries.get(key) ?? { edges: [], members: [] };
      bucket.edges.push(edge);
      countries.set(key, bucket);
    }
  }
  const weight = new Map<string, number>();
  for (const link of countryLinks) {
    const score = link.tone === "tension" || link.tone === "rapprochement" ? 3 : link.tone === "echange" ? 2 : 1;
    weight.set(link.a, (weight.get(link.a) ?? 0) + score);
    weight.set(link.b, (weight.get(link.b) ?? 0) + score);
  }
  const ranked = [...countries.entries()].sort((a, b) => {
    const linkDelta = (weight.get(b[0]) ?? 0) - (weight.get(a[0]) ?? 0);
    if (linkDelta !== 0) return linkDelta;
    return b[1].members.length - a[1].members.length;
  });
  const shownCountries = ranked;
  const size = 112;
  const radius = shownCountries.length <= 1 ? 0 : Math.max(230, (shownCountries.length * (size + 48)) / (2 * Math.PI));
  const span = radius * 2 + size + 160;
  const width = span;
  const height = span;
  const placed = shownCountries.map(([code, bucket], index) => {
    const angle = (Math.PI * 2 * index) / Math.max(shownCountries.length, 1) - Math.PI / 2;
    return {
      code,
      bucket,
      size,
      x: span / 2 + radius * Math.cos(angle),
      y: span / 2 + radius * Math.sin(angle),
      shown: bucket.members.slice(0, 8),
    };
  });
  const byCode = new Map(placed.map((item) => [item.code, item]));
  const nodeAt = new Map<string, { x: number; y: number }>();
  for (const bubble of placed) {
    bubble.shown.forEach((member, index) => {
      const angle = (Math.PI * 2 * index) / Math.max(bubble.shown.length, 1) - Math.PI / 2;
      const ring = bubble.size * 0.34;
      nodeAt.set(member.id, {
        x: bubble.x + ring * Math.cos(angle),
        y: bubble.y + ring * Math.sin(angle),
      });
    });
  }
  const visibleLinks = countryLinks.filter((item) => byCode.has(item.a) && byCode.has(item.b));
  const visibleStances = entityLinks.filter((item) => nodeAt.has(item.source) && nodeAt.has(item.target));
  const selected = visibleLinks.find((item) => `${item.a}-${item.b}` === picked) ?? null;
  const selectedStance = entityLinks.find((item) => `${item.source}-${item.target}` === picked) ?? null;
  const stage = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const drag = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null);
  const onWheel = useRef<(event: WheelEvent) => void>(() => {});
  onWheel.current = (event: WheelEvent) => {
    const frame = stage.current;
    if (!frame) return;
    event.preventDefault();
    const rect = frame.getBoundingClientRect();
    const px = event.clientX - rect.left;
    const py = event.clientY - rect.top;
    const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
    setView((current) => {
      const next = Math.min(4, Math.max(0.2, current.k * factor));
      const ratio = next / current.k;
      return { k: next, x: px - (px - current.x) * ratio, y: py - (py - current.y) * ratio };
    });
  };
  const listenWheel = useRef((event: WheelEvent) => onWheel.current(event));
  const bindStage = useRef((node: HTMLDivElement | null) => {
    if (stage.current) stage.current.removeEventListener("wheel", listenWheel.current);
    stage.current = node;
    if (node) node.addEventListener("wheel", listenWheel.current, { passive: false });
  }).current;
  const fit = () => {
    const frame = stage.current;
    if (!frame || width < 1) return;
    const k = Math.min(frame.clientWidth / width, frame.clientHeight / height, 1);
    setView({ k, x: (frame.clientWidth - width * k) / 2, y: (frame.clientHeight - height * k) / 2 });
  };
  const zoomAround = (factor: number) => {
    const frame = stage.current;
    if (!frame) return;
    const px = frame.clientWidth / 2;
    const py = frame.clientHeight / 2;
    setView((current) => {
      const next = Math.min(4, Math.max(0.2, current.k * factor));
      const ratio = next / current.k;
      return { k: next, x: px - (px - current.x) * ratio, y: py - (py - current.y) * ratio };
    });
  };
  useEffect(() => {
    fit();
    // The frame size is known after the first paint of this country set.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [width, height]);
  return (
    <Panel title="Pays, entités et liens" className="min-h-[640px]">
      <p className="px-3 pt-2 text-xs text-muted">
        Chaque grand cercle est un pays. Les petits cercles sont les entités placées dans ce pays. Un trait entre deux pays reprend le type de l&apos;interaction qui les cite ensemble. Un trait entre deux entités reprend une posture dont la citation porte encore l&apos;indice. Aucun de ces traits n&apos;est une alliance ni une hostilité attestée.
      </p>
      <div className="flex flex-wrap gap-2 px-3 pt-2 text-[11px] text-muted">
        <span><i className="mr-1 inline-block h-2 w-4 align-middle" style={{ background: LINK_COLOR.tension }} />Tension : sanction, militaire, incident, conflit</span>
        <span><i className="mr-1 inline-block h-2 w-4 align-middle" style={{ background: LINK_COLOR.rapprochement }} />Rapprochement : coopération, accord, alliance</span>
        <span><i className="mr-1 inline-block h-2 w-4 align-middle" style={{ background: LINK_COLOR.echange }} />Échange ou concurrence</span>
        <span><i className="mr-1 inline-block h-2 w-4 align-middle" style={{ background: LINK_COLOR.citation }} />Autre type, ou co-citation sans type</span>
        <span>Trait pointillé : indice de posture entre deux entités</span>
      </div>
      {shownCountries.length === 0 && <Empty>Aucune hyperarête dans ce filtre.</Empty>}
      {shownCountries.length > 0 && (
        <div className="relative p-2">
          <div className="absolute top-4 right-4 z-40 flex gap-1">
            <button type="button" className="rounded border border-line bg-surface px-2 py-1 text-xs" onClick={() => zoomAround(1.2)}>+</button>
            <button type="button" className="rounded border border-line bg-surface px-2 py-1 text-xs" onClick={() => zoomAround(1 / 1.2)}>−</button>
            <button type="button" className="rounded border border-line bg-surface px-2 py-1 text-xs" onClick={fit}>Recentrer</button>
          </div>
          <div
            ref={bindStage}
            className="relative h-[640px] cursor-grab overflow-hidden rounded border border-line bg-bg active:cursor-grabbing"
            onPointerDown={(event) => {
              if ((event.target as HTMLElement).closest("button")) return;
              drag.current = { x: event.clientX, y: event.clientY, ox: view.x, oy: view.y };
              event.currentTarget.setPointerCapture(event.pointerId);
            }}
            onPointerMove={(event) => {
              const start = drag.current;
              if (!start) return;
              setView((current) => ({ ...current, x: start.ox + event.clientX - start.x, y: start.oy + event.clientY - start.y }));
            }}
            onPointerUp={() => {
              drag.current = null;
            }}
          >
          <div className="absolute top-0 left-0" style={{ width, height, transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})`, transformOrigin: "0 0" }}>
            <svg className="absolute inset-0" width={width} height={height} aria-hidden="true">
              {visibleLinks.map((item) => {
                const from = byCode.get(item.a)!;
                const to = byCode.get(item.b)!;
                const active = picked === `${item.a}-${item.b}`;
                return (
                  <g key={`${item.a}-${item.b}`}>
                    <line
                      x1={from.x}
                      y1={from.y}
                      x2={to.x}
                      y2={to.y}
                      stroke={LINK_COLOR[item.tone] ?? LINK_COLOR.citation}
                      strokeWidth={active ? 3 : 1.6}
                      strokeOpacity={0.9}
                    />
                  </g>
                );
              })}
              {visibleStances.map((item) => {
                const from = nodeAt.get(item.source)!;
                const to = nodeAt.get(item.target)!;
                return (
                  <line
                    key={`${item.source}-${item.target}-${item.stance}`}
                    x1={from.x}
                    y1={from.y}
                    x2={to.x}
                    y2={to.y}
                    stroke={STANCE_COLOR[item.stance] ?? "#94A3B8"}
                    strokeWidth={1}
                    strokeDasharray="3 3"
                    strokeOpacity={0.85}
                  />
                );
              })}
            </svg>
            {visibleLinks.map((item) => {
              const from = byCode.get(item.a)!;
              const to = byCode.get(item.b)!;
              return (
                <button
                  key={`${item.a}-${item.b}`}
                  type="button"
                  onClick={() => setPicked(`${item.a}-${item.b}`)}
                  className="absolute z-30 -translate-x-1/2 -translate-y-1/2 rounded border bg-surface px-1.5 py-0.5 text-[10px]"
                  style={{
                    left: (from.x + to.x) / 2,
                    top: (from.y + to.y) / 2,
                    borderColor: LINK_COLOR[item.tone] ?? LINK_COLOR.citation,
                    color: LINK_COLOR[item.tone] ?? LINK_COLOR.citation,
                  }}
                >
                  {item.label}
                </button>
              );
            })}
            {placed.map((bubble) => (
              <div
                key={bubble.code}
                className="absolute rounded-full border border-cyan/40 bg-surface/90"
                style={{ width: bubble.size, height: bubble.size, left: bubble.x - bubble.size / 2, top: bubble.y - bubble.size / 2 }}
              >
                <div className="absolute -top-7 left-1/2 z-10 w-32 -translate-x-1/2 text-center">
                  <p className="text-xs text-cyan">{countryName(bubble.code)}</p>
                  <p className="font-mono text-[10px] text-faint">{`${bubble.code} · ${bubble.bucket.edges.length}`}</p>
                </div>
                {bubble.shown.map((member, index) => {
                  const angle = (Math.PI * 2 * index) / bubble.shown.length - Math.PI / 2;
                  const ring = bubble.size * 0.34;
                  const left = bubble.size / 2 + ring * Math.cos(angle);
                  const top = bubble.size / 2 + ring * Math.sin(angle);
                  const related = bubble.bucket.edges.find((item) => item.members.some((node) => node.id === member.id));
                  return (
                    <button
                      key={member.id}
                      type="button"
                      title={member.name}
                      onClick={() => related && onPick(related.id)}
                      className="absolute z-20 w-[4.4rem] -translate-x-1/2 -translate-y-1/2 rounded-full border bg-raised px-1 py-1 text-center text-[10px] leading-tight"
                      style={{ left, top, borderColor: color(member.type) }}
                    >
                      <span className="line-clamp-2">{member.name}</span>
                    </button>
                  );
                })}
                {bubble.bucket.members.length > bubble.shown.length && (
                  <span className="absolute right-3 bottom-3 text-[10px] text-faint">+{bubble.bucket.members.length - bubble.shown.length}</span>
                )}
              </div>
            ))}
          </div>
          </div>
          <p className="px-1 pt-1 text-[11px] text-faint">Molette pour zoomer, glisser pour déplacer. Tous les pays du filtre sont dans le champ.</p>
        </div>
      )}
      {selected && (
        <div className="space-y-1 border-t border-line px-3 py-2 text-xs">
          <p className="text-cyan">{countryName(selected.a)} — {countryName(selected.b)} · {selected.label}</p>
          <p className="text-muted">{selected.reading}</p>
          {selected.titles.map((title) => <p key={title}>{title}</p>)}
          <button type="button" className="text-cyan" onClick={() => selected.hyperedge_ids[0] && onPick(selected.hyperedge_ids[0])}>Ouvrir l&apos;interaction</button>
        </div>
      )}
      {selectedStance && (
        <div className="space-y-1 border-t border-line px-3 py-2 text-xs">
          <p>{selectedStance.source_name} — {selectedStance.target_name} · {selectedStance.label}</p>
          <p className="text-muted">{selectedStance.reading}</p>
          {selectedStance.quote && <p className="text-faint">{selectedStance.quote}</p>}
        </div>
      )}
      {visibleStances.length > 0 && (
        <ul className="space-y-1 px-3 pb-3 text-xs">
          {visibleStances.map((item) => (
            <li key={`${item.source}-${item.target}-${item.stance}`}>
              <button type="button" className="text-left text-cyan" onClick={() => setPicked(`${item.source}-${item.target}`)}>
                {item.source_name} — {item.target_name} · {item.label}
              </button>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

function EdgeList({ edges, ready, current, onPick }: { edges: Edge[]; ready: boolean; current?: string; onPick: (id: string) => void }) {
  return (
    <Panel title="Hyperarêtes" className="max-h-[720px] min-h-0">
      <ul className="max-h-[660px] space-y-1 overflow-y-auto p-2 text-xs">
        {ready && edges.length === 0 && <Empty>Aucune hyperarête dans ce filtre.</Empty>}
        {edges.map((item) => (
          <li key={item.id}>
            <button type="button" onClick={() => onPick(item.id)} className={`w-full rounded border px-2 py-1.5 text-left ${current === item.id ? "border-cyan" : "border-line"}`}>
              <span className="line-clamp-2">{item.title}</span>
              <span className="mt-1 flex flex-wrap gap-1">
                <Badge>{KIND[item.interaction_type] ?? item.interaction_type}</Badge>
                <Badge>{item.members.length}</Badge>
                {item.country && <Badge>{item.country}</Badge>}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Detail({ edge }: { edge?: Edge }) {
  return (
    <Panel title={edge ? "Interaction collective" : "Hypergraphe"} className="min-h-[420px]">
      {!edge && <Empty>Choisissez une hyperarête.</Empty>}
      {edge && (
        <div className="space-y-3 p-3">
          <div className="flex flex-wrap gap-1 text-[11px]">
            <Badge tone="cyan">{KIND[edge.interaction_type] ?? edge.interaction_type}</Badge>
            {edge.category && <Badge>{category(edge.category).label}</Badge>}
            <Badge>confiance {edge.confidence.toFixed(2)}</Badge>
            {edge.valid_from && <Badge>{edge.valid_from.slice(0, 10)}</Badge>}
            {edge.noisy && <Badge tone="amber">extraction large</Badge>}
          </div>
          {edge.type_reading && <p className="max-w-3xl text-xs text-muted">{edge.type_reading}</p>}
          <Ring edge={edge} />
          <p className="max-w-3xl text-xs text-muted">{edge.reading}</p>
          <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs">
            <Link className="text-cyan" href={`/events?event=${edge.event_id}`}>Fiche événement</Link>
            <Link className="text-cyan" href={`/media?event=${edge.event_id}`}>Documents</Link>
            <Link className="text-cyan" href="/investigations">Investigations</Link>
            <Link className="text-cyan" href="/dashboard">Tableau de bord</Link>
            <Link className="text-cyan" href="/alerts">Alertes</Link>
          </div>
          <ul className="space-y-2 text-xs">
            {edge.members.map((member) => (
              <li key={member.id} className="rounded border border-line p-2">
                <Link className="text-cyan" href={`/graph?entity=${member.id}`}>{member.name}</Link>
                {" · "}{roleLabel(member.role)}
                {member.role_confidence !== null && <span className="text-faint"> · {member.role_confidence.toFixed(2)}</span>}
                <p className="mt-1 text-muted">{member.role_justification}</p>
                {member.role_quote && <p className="mt-1 text-faint">{member.role_quote}</p>}
              </li>
            ))}
          </ul>
          <ul className="space-y-2 text-xs">
            {edge.evidence.length === 0 && <Empty>Aucune assertion chargée pour cette hyperarête.</Empty>}
            {edge.evidence.map((item) => (
              <li key={item.claim_id} className="rounded border border-line p-2">
                <p>{item.quote || "Assertion sans passage conservé."}</p>
                <p className="mt-1 text-faint">assertion {item.claim_id.slice(0, 8)} · document {item.document_id.slice(0, 8)}{item.predicate ? ` · ${item.predicate}` : ""}</p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Panel>
  );
}

function GroupColumn({ groups, reason, bridges, hypotheses, onPick }: {
  groups: Group[];
  reason?: string;
  bridges: { id: string; name: string }[];
  hypotheses: Payload["structural_hypotheses"];
  onPick: (index: number) => void;
}) {
  return (
    <div className="space-y-3">
      <Panel title="Groupes hypothétiques" className="max-h-80 overflow-y-auto">
        <div className="space-y-2 p-2 text-xs">
          {groups.length === 0 && <p className="text-muted">{reason || "Aucun groupe répété."}</p>}
          {groups.map((item, index) => (
            <button key={item.members.join("-")} type="button" onClick={() => onPick(index)} className="block w-full rounded border border-line p-2 text-left">
              <Badge tone={item.kind === "media_reprint" ? "amber" : "muted"}>{KIND[item.kind] ?? item.kind}</Badge>
              <p className="mt-1 line-clamp-3">{item.member_names.slice(0, 6).join(", ")}</p>
              <p className="text-faint">{`${item.story_count} couverture${item.story_count > 1 ? "s" : ""} · ${item.independent_sources} source${item.independent_sources > 1 ? "s" : ""}`}</p>
            </button>
          ))}
        </div>
      </Panel>
      <Panel title="Acteurs qui relient des groupes">
        <NameList items={bridges} empty="Aucun acteur ne relie deux groupes répétés." />
      </Panel>
      <Panel title="Hypothèses du graphe binaire" className="max-h-64 overflow-y-auto">
        <ul className="space-y-2 p-2 text-xs">
          {hypotheses.map((item) => (
            <li key={item.id}>
              <Badge>{item.kind}</Badge>
              <p className="mt-1">{item.members.join(", ")}</p>
              <p className="text-faint">{item.reading}</p>
              {item.member_ids[0] && <Link className="text-cyan" href={`/graph?entity=${item.member_ids[0]}`}>Voir dans le graphe</Link>}
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

function NameList({ items, empty }: { items: { id: string; name: string }[]; empty: string }) {
  return (
    <ul className="space-y-1 p-3 text-xs">
      {items.length === 0 && <Empty>{empty}</Empty>}
      {items.map((item) => (
        <li key={item.id}><Link className="text-cyan" href={`/graph?entity=${item.id}`}>{item.name}</Link></li>
      ))}
    </ul>
  );
}

function ChangeList({ title, items, empty }: { title: string; items: Change[]; empty: string }) {
  return (
    <section className="min-w-0">
      <h2 className="mb-1 text-sm">{title}</h2>
      {items.length === 0 && <Empty>{empty}</Empty>}
      {items.map((item) => (
        <div key={`${title}-${item.label}-${item.change ?? ""}`} className="mb-2 rounded border border-line p-2">
          <p>{item.label}</p>
          {item.parts && item.parts.length > 0 && <p className="text-faint">Vers : {item.parts.filter(Boolean).join(" ; ")}</p>}
          {item.before_stories != null && item.after_stories != null && <p className="text-faint">{`${item.before_stories} puis ${item.after_stories} couvertures`}</p>}
          {(item.members_added ?? []).length > 0 && <p className="text-faint">Entrants : {item.members_added?.map((member) => member.name).join(", ")}</p>}
          {(item.members_removed ?? []).length > 0 && <p className="text-faint">Sortants : {item.members_removed?.map((member) => member.name).join(", ")}</p>}
          <p className="text-faint">Hypothèse, pas une faction.</p>
        </div>
      ))}
    </section>
  );
}
