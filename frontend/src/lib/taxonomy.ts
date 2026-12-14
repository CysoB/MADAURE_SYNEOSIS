export const CATEGORIES = {
  political_violence: { label: "Conflits et sécurité", color: "#F43F5E" },
  protest: { label: "Manifestation", color: "#F59E0B" },
  diplomacy: { label: "Diplomatie", color: "#8B5CF6" },
  domestic_politics: { label: "Politique intérieure", color: "#A78BFA" },
  defense: { label: "Défense", color: "#FB7185" },
  economy: { label: "Économie et finance", color: "#22D3EE" },
  energy: { label: "Énergie", color: "#FBBF24" },
  technology: { label: "Technologie", color: "#38BDF8" },
  cyber: { label: "Cybersécurité", color: "#10B981" },
  sport: { label: "Sport", color: "#4ADE80" },
  natural_disaster: { label: "Catastrophe naturelle", color: "#FB923C" },
  health: { label: "Santé", color: "#F472B6" },
  society: { label: "Société et environnement", color: "#F59E0B" },
  other: { label: "Autre", color: "#94A3B8" },
} as const;

export type Category = keyof typeof CATEGORIES;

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
