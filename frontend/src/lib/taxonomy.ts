export const CATEGORIES = {
  political_violence: { label: "Conflits et sécurité", color: "#F43F5E" },
  protest: { label: "Manifestation", color: "#F59E0B" },
  diplomacy: { label: "Diplomatie", color: "#8B5CF6" },
  domestic_politics: { label: "Politique intérieure", color: "#A78BFA" },
  defense: { label: "Défense", color: "#FB7185" },
  justice: { label: "Justice et criminalité", color: "#C084FC" },
  economy: { label: "Économie et finance", color: "#22D3EE" },
  energy: { label: "Énergie", color: "#FBBF24" },
  technology: { label: "Technologie", color: "#38BDF8" },
  cyber: { label: "Cybersécurité", color: "#10B981" },
  sport: { label: "Sport", color: "#4ADE80" },
  natural_disaster: { label: "Catastrophe naturelle", color: "#FB923C" },
  health: { label: "Santé", color: "#F472B6" },
  society: { label: "Société et environnement", color: "#F59E0B" },
  accident: { label: "Accident", color: "#FDBA74" },
  culture: { label: "Culture et médias", color: "#5EEAD4" },
  other: { label: "Autre", color: "#94A3B8" },
} as const;

export type Category = keyof typeof CATEGORIES;

/** Chart steps of the taxonomy hues (cyan, amber, violet, green), validated on the panel
 * surface for lightness, contrast (>= 3:1) and colour-blind separation (all pairs >= 8).
 * Four hues only: beyond that, the dash and the symbol carry identity, with a direct label. */
export const CHART_HUES = { cyan: "#0891B2", amber: "#D97706", violet: "#8B5CF6", green: "#10B981" } as const;
export const CHART_INK = { text: "#E6EDF7", axis: "#8A9BB4", grid: "rgba(138,155,180,0.12)", surface: "#0A0F1B", muted: "#475569" } as const;

type LineStyle = { color: string; dash: "solid" | "dashed" | "dotted"; symbol: "circle" | "rect" | "triangle" | "diamond" };
/** Fixed per category: a filter never repaints a series. */
export const CHART_STYLE: Record<Category, LineStyle> = {
  political_violence: { color: CHART_HUES.amber, dash: "solid", symbol: "circle" },
  diplomacy: { color: CHART_HUES.violet, dash: "solid", symbol: "rect" },
  economy: { color: CHART_HUES.cyan, dash: "solid", symbol: "triangle" },
  cyber: { color: CHART_HUES.green, dash: "solid", symbol: "diamond" },
  protest: { color: CHART_HUES.amber, dash: "dashed", symbol: "rect" },
  domestic_politics: { color: CHART_HUES.violet, dash: "dashed", symbol: "circle" },
  technology: { color: CHART_HUES.cyan, dash: "dashed", symbol: "diamond" },
  sport: { color: CHART_HUES.green, dash: "dashed", symbol: "triangle" },
  energy: { color: CHART_HUES.amber, dash: "dotted", symbol: "triangle" },
  health: { color: CHART_HUES.violet, dash: "dotted", symbol: "diamond" },
  defense: { color: CHART_HUES.cyan, dash: "dotted", symbol: "circle" },
  society: { color: CHART_HUES.green, dash: "dotted", symbol: "rect" },
  natural_disaster: { color: CHART_HUES.amber, dash: "dashed", symbol: "diamond" },
  justice: { color: CHART_HUES.violet, dash: "solid", symbol: "triangle" },
  accident: { color: CHART_HUES.amber, dash: "solid", symbol: "diamond" },
  culture: { color: CHART_HUES.green, dash: "solid", symbol: "circle" },
  other: { color: CHART_INK.axis, dash: "dotted", symbol: "circle" },
};

export function category(key: string | null | undefined) {
  return CATEGORIES[(key ?? "other") as Category] ?? CATEGORIES.other;
}

export function hexToRgb(hex: string, alpha = 255): [number, number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255, alpha];
}

export const CONFIRMATION = {
  single_source: { label: "Source unique", tone: "amber" },
  corroborated: { label: "Corroboré", tone: "cyan" },
  widely_reported: { label: "Largement rapporté", tone: "green" },
} as const;

/** Who controls the source. Neutral hues: the group is a fact of its sheet, not a verdict. */
export const OWNERSHIP: Record<string, { label: string; color: string }> = {
  state_controlled: { label: "Contrôlé par l'État", color: "#D97706" },
  foreign_state_media: { label: "Média d'État étranger", color: "#FBBF24" },
  independent_public: { label: "Public indépendant", color: "#0891B2" },
  private: { label: "Privé", color: "#8B5CF6" },
  partisan: { label: "Partisan", color: "#F472B6" },
  unknown: { label: "Non renseigné", color: "#475569" },
};

export const EPISTEMIC = {
  verified_fact: { label: "Fait vérifié", tone: "green" },
  reported_claim: { label: "Assertion rapportée", tone: "cyan" },
  inference: { label: "Inférence", tone: "violet" },
  hypothesis: { label: "Hypothèse", tone: "amber" },
  prediction: { label: "Prévision", tone: "red" },
} as const;

export const ENTITY_TYPES: Record<string, { label: string; color: string }> = {
  person: { label: "Personne", color: "#22D3EE" },
  organization: { label: "Organisation", color: "#8B5CF6" },
  armed_group: { label: "Groupe armé", color: "#F43F5E" },
  place: { label: "Lieu", color: "#10B981" },
  location: { label: "Lieu", color: "#10B981" },
  city: { label: "Ville", color: "#10B981" },
  country: { label: "Pays", color: "#34D399" },
  facility: { label: "Infrastructure", color: "#F59E0B" },
  event: { label: "Événement nommé", color: "#FB923C" },
};

export const RELATION_TYPES: Record<string, string> = {
  participant_in: "participe à",
  located_in: "situé à",
  co_mentioned: "co-mentionné",
  related_event: "événement lié",
  claim: "assertion",
  stance: "posture",
};
