"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { toast } from "sonner";

import { Badge, Button, Panel } from "@/components/ui/primitives";
import { api, type Schemas, unwrap } from "@/lib/api";
import { formatNumber, formatUtc } from "@/lib/format";

import { NumberRow, Row, Toggle } from "./fields";
import { PROFILES } from "./labels";

const STAGES: Record<string, string> = { embed: "Vecteurs", entities: "Entités", rules: "Règles", translate: "Traduction" };
type Progress = { step: string; done?: number; total?: number; error?: string };

function Calibration({ flow }: { flow: Schemas["FlowOut"] }) {
  const client = useQueryClient();
  const progress = useQuery({
    queryKey: ["calibration"],
    queryFn: () => unwrap(api.GET("/flow/calibration")) as Promise<unknown> as Promise<Progress>,
    refetchInterval: (q) => (["aucune", "terminée", "échec"].includes(q.state.data?.step ?? "aucune") ? false : 2000),
  });
  const step = progress.data?.step ?? "aucune";
  const running = !["aucune", "terminée", "échec"].includes(step);
  const was = useRef(false);
  useEffect(() => {
    if (was.current && !running) void client.invalidateQueries({ queryKey: ["flow"] });
    was.current = running;
  }, [running, client]);
  const start = useMutation({
    mutationFn: () => unwrap(api.POST("/flow/calibrate")),
    onSuccess: () => void progress.refetch(),
    onError: (e) => toast.error((e as Error).message),
  });
  const c = flow.calibration;
  return (
    <div className="border-t border-line p-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-xs">Calibration</h3>
        <span className="text-[11px] text-muted">{c ? `${formatUtc(c.at)}, ${formatNumber(c.seconds)} s` : "jamais faite sur ce poste"}</span>
        {running && <Badge tone="cyan">{step === "attente" ? "attend son tour" : `${STAGES[step] ?? step}, ${(progress.data?.done ?? 0) + 1} sur ${progress.data?.total}`}</Badge>}
        {step === "échec" && <Badge tone="red">échec : {progress.data?.error}</Badge>}
        <Button className="ml-auto" disabled={running || start.isPending} onClick={() => start.mutate()}>Recalibrer</Button>
      </div>
      {c && (
        <table className="mt-2 w-full text-xs">
          <thead className="text-left text-[11px] text-muted"><tr><th className="font-medium">Étape</th><th className="text-right font-medium">Articles par minute</th><th className="text-right font-medium">Mémoire</th></tr></thead>
          <tbody>
            {Object.keys(STAGES).flatMap((name) => { const s = (c.steps as Record<string, { per_minute: number; mb: number }>)[name]; return s ? [[name, s] as const] : []; }).map(([name, s]) => (
              <tr key={name} className="border-t border-line/50"><td className="py-1">{STAGES[name] ?? name}</td><td className="text-right font-mono tabular-nums">{formatNumber(s.per_minute)}</td><td className="text-right font-mono tabular-nums">{s.mb < 50 ? "celle des entités" : `${formatNumber(s.mb)} Mo`}</td></tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="mt-2 text-[11px] leading-snug text-muted">Mesure sur 16 textes inventés fournis avec l’application, en moins de dix minutes. Les autres calculs attendent.</p>
    </div>
  );
}

export function MachinePanel({ flow, draft, onChange, onProfile }: {
  flow: Schemas["FlowOut"]; draft: Schemas["FlowSettings"]; onChange: (path: string, value: unknown) => void; onProfile: (p: string) => void;
}) {
  const m = flow.machine;
  const gpu = m.gpu as { name: string; memory_mb: number | null; usable: boolean } | null | undefined;
  const suggested = flow.calibration?.suggested;
  return (
    <Panel title="Machine">
      <p className="px-3 pt-3 font-mono text-[11px] text-muted">
        {formatNumber(m.memory_mb / 1024)} Go · {m.cores} cœurs · Docker {m.docker_memory_mb ? `${formatNumber(m.docker_memory_mb / 1024, 1)} Go` : "non détecté"} · {gpu ? `${gpu.name}${gpu.usable ? "" : " (non utilisable)"}` : "sans carte graphique"}
      </p>
      <div role="radiogroup" aria-label="Profil" className="grid gap-2 p-3 sm:grid-cols-2 xl:grid-cols-4">
        {PROFILES.map(([key, name, text]) => (
          <button
            key={key}
            type="button"
            role="radio"
            aria-checked={draft.profile === key}
            onClick={() => onProfile(key)}
            className={`rounded-lg border px-3 py-2 text-left transition-colors focus-visible:outline-2 focus-visible:outline-cyan ${draft.profile === key ? "border-cyan/60 bg-cyan/10" : "border-line hover:border-line-strong"}`}
          >
            <span className="flex items-center gap-2 text-xs">{name}{suggested === key && <Badge tone="green">conseillé</Badge>}</span>
            <span className="mt-0.5 block text-[11px] leading-snug text-muted">{text}</span>
          </button>
        ))}
      </div>
      <NumberRow label="Mémoire accordée" hint="Programmes et conteneurs de Synoesis compris." unit="Mo" min={2048} max={262144} step={256} value={draft.memory_mb ?? null} onChange={(v) => onChange("memory_mb", v)} />
      <NumberRow label="Cœurs accordés" hint={`Ce poste en a ${m.cores}.`} min={1} max={128} value={draft.cores ?? null} onChange={(v) => onChange("cores", v)} />
      <Row label="Carte graphique" hint={gpu ? (gpu.usable ? "Vecteurs, reclassement et traduction." : "Présente, mais les bibliothèques installées ne savent pas s’en servir. Voir la documentation.") : "Aucune carte CUDA sur ce poste."}>
        <Toggle label="Utiliser la carte graphique" checked={!!draft.gpu} disabled={!gpu?.usable} onChange={(v) => onChange("gpu", v)} />
      </Row>
      <Calibration flow={flow} />
    </Panel>
  );
}
