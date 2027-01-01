/** Names of the settings, as the screen and the history write them. */
export const STEPS = [
  ["embed", "Vecteurs et index", "Rend un article cherchable. Sans elle, rien ne suit."],
  ["entities", "Entités", "Personnes, lieux, organisations."],
  ["rules", "Affirmations par règles", "Faits et événements, sans modèle de langue."],
  ["llm", "Lecture par modèle de langue", "Articles importants seulement, sur le quota gratuit."],
  ["translate", "Traduction", "Sur ce poste, sans quota."],
  ["recheck", "Revérification", "Articles modifiés ou retirés par leur éditeur."],
] as const;
export const SHARES = [["embed", "Vecteurs"], ["analysis", "Analyse"], ["translate", "Traduction"], ["other", "Autres calculs"]] as const;
export const LLM = [["claims", "Extraction"], ["titles", "Titres"], ["investigations", "Questions et enquêtes"], ["benches", "Bancs de mesure"]] as const;
export const FAMILIES = ["agence", "média", "officiel", "ONG", "réseau social", "capteur"] as const;
export const DAYS = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"] as const;
export const PROFILES = [
  ["léger", "Léger", "Environ 8 Go. Traduit les titres seulement."],
  ["standard", "Standard", "Environ 16 Go."],
  ["puissant", "Puissant", "32 Go, ou carte graphique utilisable."],
  ["personnalisé", "Personnalisé", "Vos propres valeurs."],
] as const;
export const LANGUAGES: Record<string, string> = {
  ar: "arabe", de: "allemand", en: "anglais", es: "espagnol", it: "italien", ja: "japonais", ko: "coréen",
  pl: "polonais", pt: "portugais", ru: "russe", uk: "ukrainien", vi: "vietnamien", zh: "chinois",
};
const NAMES: Record<string, string> = {
  collect: "collecte", analyse: "analyse", profile: "profil", memory_mb: "mémoire", cores: "cœurs", gpu: "carte graphique",
  intensity: "intensité", collect_per_hour: "collecte par heure", analyse_per_hour: "analyse par heure", hours: "plages horaires",
  backlog_limit: "seuil de freinage", fetchers: "visites simultanées", steps: "étape", batch: "lot", social: "réseaux sociaux",
  sensors: "capteurs", translate_scope: "étendue de traduction", translate_languages: "langues traduites", shares: "part de temps",
  analysis_min: "minimum de l’analyse", freshness: "fraîcheur", llm_shares: "part du quota", raw_days: "pages brutes",
  disk_min_gb: "disque libre", follow: "suivi",
};
export function settingName(path: string): string {
  const [head, ...rest] = path.split(".");
  return [NAMES[head] ?? head, ...rest].join(" · ");
}
export function settingValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "aucun";
  if (typeof value === "boolean") return value ? "oui" : "non";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "tout";
  return String(value);
}
