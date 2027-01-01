"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Upload } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { EstimatePanel } from "@/components/flow/EstimatePanel";
import { Choice, type Draft, get, INPUT, ListRow, NumberRow, Row, set, Slider, Toggle } from "@/components/flow/fields";
import { DAYS, FAMILIES, LANGUAGES, LLM, settingName, settingValue, SHARES, STEPS } from "@/components/flow/labels";
import { MachinePanel } from "@/components/flow/MachinePanel";
import { Badge, Button, Empty, Panel } from "@/components/ui/primitives";
import { api, type Schemas, unwrap } from "@/lib/api";
import { formatUtc } from "@/lib/format";

type Settings = Schemas["FlowSettings"];

/** The two switches act at once: a draft must not bring their old state back. */
function rest(edits: Settings | null): Draft {
  return Object.fromEntries(Object.entries(edits ?? {}).filter(([key]) => key !== "collect" && key !== "analyse"));
}

/** Waits for the user to pause before asking the server. */
function useSettled<T>(value: T, ms = 350): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

function Files({ onRead }: { onRead: (s: Settings) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const save = async () => {
    const file = await unwrap(api.GET("/flow/export"));
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(file, null, 2)], { type: "application/json" }));
    link.download = "synoesis-reglages.json";
    link.click();
    URL.revokeObjectURL(link.href);
  };
  const read = async (file?: File) => {
    if (!file) return;
    try {
      onRead(await unwrap(api.POST("/flow/import", { body: JSON.parse(await file.text()) })));
      toast.success("Fichier lu", { description: "Vérifier l’effet, puis appliquer." });
    } catch (e) {
      toast.error("Fichier refusé", { description: (e as Error).message });
    }
    if (input.current) input.current.value = "";
  };
  return (
    <span className="ml-auto flex gap-1">
      <input ref={input} type="file" accept="application/json" className="sr-only" aria-label="Fichier de réglages" onChange={(e) => void read(e.target.files?.[0])} />
      <Button tone="ghost" onClick={() => input.current?.click()}><Upload className="size-3.5" aria-hidden /> Importer</Button>
      <Button tone="ghost" onClick={() => void save()}><Download className="size-3.5" aria-hidden /> Exporter</Button>
    </span>
  );
}

export default function Page() {
  const client = useQueryClient();
  const flow = useQuery({ queryKey: ["flow"], queryFn: () => unwrap(api.GET("/flow")) });
  const [edits, setEdits] = useState<Settings | null>(null);
  const draft = edits ?? flow.data?.settings;
  const settled = useSettled(edits);
  const estimate = useQuery({
    queryKey: ["flow-estimate", settled, flow.data?.settings],
    queryFn: () => unwrap(api.POST("/flow/estimate", { body: rest(settled) as Record<string, never> })),
    enabled: !!flow.data,
    retry: false,
    placeholderData: keepPreviousData,
  });
  const save = useMutation({
    mutationFn: (values: Draft) => unwrap(api.PATCH("/flow", { body: values as Record<string, never> })),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["flow"] });
      setEdits(null);
      toast.success("Réglages appliqués");
    },
    onError: (e) => toast.error((e as Error).message),
  });
  const profile = useMutation({
    mutationFn: (name: string) => unwrap(api.POST("/flow/profile", { body: { profile: name as Settings["profile"] & string } })),
    onSuccess: (found) => setEdits(found),
    onError: (e) => toast.error((e as Error).message),
  });
  if (flow.isError) return <Empty>Réglages indisponibles : l’API ne répond pas. Lancer « python -m synoesis.ops up ».</Empty>;
  if (!flow.data || !draft) return <Empty>Lecture des réglages…</Empty>;
  const d = draft as unknown as Draft;
  const change = (path: string, value: unknown) => setEdits(set(d, path, value) as unknown as Settings);
  const num = (path: string) => get(d, path) as number | null;
  const hours = draft.hours!;
  const scope = draft.translate_scope ?? "début";
  const chosen = draft.translate_languages ?? [];
  return (
    <div className="h-full overflow-y-auto p-3" data-testid="flow">
      <header className="panel mb-3 flex flex-wrap items-center gap-x-6 gap-y-2 px-3 py-2.5">
        <h1 className="text-sm font-medium">Ingestion et analyse</h1>
        {(["collect", "analyse"] as const).map((key) => (
          <span key={key} className="flex items-center gap-2 text-xs">
            <Toggle label={key === "collect" ? "Collecte" : "Analyse"} checked={!!flow.data.settings[key]} disabled={save.isPending} onChange={(v) => save.mutate({ [key]: v })} />
            {key === "collect" ? "Collecte" : "Analyse"}
            <span className="text-muted">{flow.data.settings[key] ? "active" : "en pause"}</span>
          </span>
        ))}
        {!flow.data.worker && <Badge tone="amber">worker arrêté : rien ne tourne</Badge>}
        <Files onRead={setEdits} />
      </header>
      <div className="grid items-start gap-3 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="space-y-3">
          <MachinePanel flow={flow.data} draft={draft} onChange={change} onProfile={(p) => profile.mutate(p)} />
          <Panel title="Débit">
            <Row label="Intensité" hint="Part du temps où la machine calcule.">
              <span className="text-[11px] text-muted">discret</span>
              <Slider label="Intensité" min={10} value={draft.intensity ?? 80} onChange={(v) => change("intensity", v)} />
              <span className="text-[11px] text-muted">maximal</span>
              <span className="w-12 text-right font-mono text-xs tabular-nums">{draft.intensity} %</span>
            </Row>
            <NumberRow label="Collecte visée" hint="Les sources prioritaires continuent au-delà." unit="par heure" min={10} max={100000} step={10} empty="sans limite" value={num("collect_per_hour")} onChange={(v) => change("collect_per_hour", v)} />
            <NumberRow label="Analyse visée" unit="par heure" min={10} max={100000} step={10} empty="sans limite" value={num("analyse_per_hour")} onChange={(v) => change("analyse_per_hour", v)} />
            <NumberRow label="Seuil de freinage" hint="Au-delà, les sources peu prioritaires sont visitées moins souvent. Rien n’est jeté." unit="articles" min={20} max={100000} step={10} value={num("backlog_limit")} onChange={(v) => change("backlog_limit", v)} />
            <NumberRow label="Sites visités en même temps" min={1} max={32} value={num("fetchers")} onChange={(v) => change("fetchers", v)} />
          </Panel>
          <Panel title="Plages horaires">
            <Row label="Heures de travail" hint="Heure de ce poste."><Toggle label="Heures de travail" checked={!!hours.enabled} onChange={(v) => change("hours.enabled", v)} /></Row>
            {hours.enabled && (
              <>
                <Row label="De, à">
                  <input type="time" aria-label="Début" value={hours.start} onChange={(e) => change("hours.start", e.target.value)} className={INPUT} />
                  <input type="time" aria-label="Fin" value={hours.end} onChange={(e) => change("hours.end", e.target.value)} className={INPUT} />
                </Row>
                <Row label="Jours">
                  {DAYS.map((name, i) => {
                    const on = (hours.days ?? []).includes(i);
                    return <Button key={name} tone={on ? "primary" : "ghost"} aria-pressed={on} className="px-1.5" onClick={() => change("hours.days", on ? hours.days!.filter((x) => x !== i) : [...(hours.days ?? []), i].sort())}>{name}</Button>;
                  })}
                </Row>
                <Row label="Pendant ces heures"><Choice label="Pendant ces heures" value={hours.mode ?? "discret"} options={[["discret", "Discret"], ["pause", "Tout en pause"]]} onChange={(v) => change("hours.mode", v)} /></Row>
                <Row label="Rattraper la nuit" hint="Pleine vitesse hors de ces heures."><Toggle label="Rattraper la nuit" checked={!!hours.night_catch_up} onChange={(v) => change("hours.night_catch_up", v)} /></Row>
              </>
            )}
          </Panel>
          <Panel title="Étapes">
            {STEPS.map(([key, name, hint]) => (
              <Row key={key} label={name} hint={hint}><Choice label={name} value={draft.steps![key]} options={[["on", "Active"], ["pause", "En pause"], ["off", "Désactivée"]]} onChange={(v) => change(`steps.${key}`, v)} /></Row>
            ))}
            <Row label="Traduire"><Choice label="Traduire" value={scope} options={[["titres", "Titres"], ["début", "Titre et début"], ["texte", "Tout le texte"]]} onChange={(v) => change("translate_scope", v)} /></Row>
            <div className="border-b border-line/50 px-3 py-2">
              <p className="text-xs">Langues traduites</p>
              <p className="text-[11px] text-muted">{chosen.length ? "Les autres restent en file." : "Toutes."}</p>
              <div className="mt-1.5 flex flex-wrap gap-1">
                {Object.entries(LANGUAGES).map(([code, name]) => {
                  const on = chosen.includes(code);
                  return <Button key={code} tone={on ? "primary" : "default"} aria-pressed={on} className="px-2 py-1 text-[11px]" onClick={() => change("translate_languages", on ? chosen.filter((c) => c !== code) : [...chosen, code])}>{name}</Button>;
                })}
              </div>
            </div>
            <Row label="Réseaux sociaux"><Toggle label="Réseaux sociaux" checked={!!draft.social} onChange={(v) => change("social", v)} /></Row>
            <Row label="Capteurs" hint="Séismes, feux, avions, coupures d’Internet."><Toggle label="Capteurs" checked={!!draft.sensors} onChange={(v) => change("sensors", v)} /></Row>
          </Panel>
          <div className="grid gap-3 xl:grid-cols-2">
            <Panel title="Parts de temps de calcul">
              {SHARES.map(([key, name]) => (
                <Row key={key} label={name}><Slider label={`Part : ${name}`} min={5} value={draft.shares![key]} onChange={(v) => change(`shares.${key}`, v)} /><span className="w-10 text-right font-mono text-xs tabular-nums">{draft.shares![key]}</span></Row>
              ))}
              <Row label="Minimum garanti à l’analyse"><Slider label="Minimum garanti à l’analyse" min={10} max={90} value={draft.analysis_min ?? 40} onChange={(v) => change("analysis_min", v)} /><span className="w-10 text-right font-mono text-xs tabular-nums">{draft.analysis_min} %</span></Row>
            </Panel>
            <Panel title="Quota des modèles de langue">
              {LLM.map(([key, name]) => (
                <Row key={key} label={name}><Slider label={`Quota : ${name}`} value={draft.llm_shares![key]} onChange={(v) => change(`llm_shares.${key}`, v)} /><span className="w-10 text-right font-mono text-xs tabular-nums">{draft.llm_shares![key]}</span></Row>
              ))}
              <p className="px-3 py-2 text-[11px] leading-snug text-muted">Part garantie, pas un plafond. Vos questions passent toujours d’abord.</p>
            </Panel>
            <Panel title="Fraîcheur visée">
              {FAMILIES.map((f) => <NumberRow key={f} label={f} unit="minutes" min={5} max={10080} step={5} value={num(`freshness.${f}`)} onChange={(v) => change(`freshness.${f}`, v)} />)}
            </Panel>
            <div className="space-y-3">
              <Panel title="Suivre en priorité">
                <ListRow label="Pays" hint="Codes à deux lettres." value={draft.follow!.countries ?? []} onChange={(v) => change("follow.countries", v)} />
                <ListRow label="Acteurs" value={draft.follow!.actors ?? []} onChange={(v) => change("follow.actors", v)} />
                <ListRow label="Langues" hint="Codes : ar, ru…" value={draft.follow!.languages ?? []} onChange={(v) => change("follow.languages", v)} />
                <div className="flex flex-wrap gap-1 px-3 py-2">
                  {flow.data.regions.map((r) => {
                    const mine = draft.follow!.regions ?? [], on = mine.includes(r);
                    return <Button key={r} tone={on ? "primary" : "default"} aria-pressed={on} className="px-2 py-1 text-[11px]" onClick={() => change("follow.regions", on ? mine.filter((x) => x !== r) : [...mine, r])}>{r}</Button>;
                  })}
                </div>
              </Panel>
              <Panel title="Disque">
                <NumberRow label="Garder les pages brutes" hint="0 : toujours. Seules les pages d’articles analysés sont supprimées ; le texte et les preuves restent." unit="jours" min={0} max={3650} value={num("raw_days")} onChange={(v) => change("raw_days", v)} />
                <NumberRow label="Arrêter la collecte sous" unit="Go libres" min={2} max={10000} value={num("disk_min_gb")} onChange={(v) => change("disk_min_gb", v)} />
              </Panel>
            </div>
          </div>
          <Panel title="Historique">
            {flow.data.history.length === 0 && <Empty>Aucun réglage changé. Les valeurs par défaut s’appliquent.</Empty>}
            <ul className="divide-y divide-line/50 text-xs" data-testid="flow-history">
              {flow.data.history.map((h) => (
                <li key={h.at} className="px-3 py-1.5">
                  <span className="font-mono text-[11px] text-muted">{formatUtc(h.at)} · {h.actor}</span>
                  {(Object.entries(h.changes) as [string, [unknown, unknown]][]).map(([path, [old, value]]) => <p key={path}>{settingName(path)} : <span className="font-mono text-muted">{settingValue(old)}</span> → <span className="font-mono">{settingValue(value)}</span></p>)}
                </li>
              ))}
            </ul>
          </Panel>
          <p className="pb-2 text-[11px] text-muted">Priorité, rythme et pause de chaque source : <Link href="/sources" className="text-cyan hover:underline">Sources</Link>. Files et retards : <Link href="/health" className="text-cyan hover:underline">Santé</Link>.</p>
        </div>
        <EstimatePanel
          estimate={estimate.data}
          error={estimate.isError ? (estimate.error as Error).message : undefined}
          pending={estimate.isFetching || settled !== edits}
          saving={save.isPending}
          onSave={() => save.mutate(rest(edits))}
          onReset={() => setEdits(null)}
        />
      </div>
    </div>
  );
}
