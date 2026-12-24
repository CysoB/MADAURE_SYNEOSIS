"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { LivingBriefPanel } from "@/components/watchlists/LivingBrief";
import { Badge, Button, Panel } from "@/components/ui/primitives";
import { API_BASE, api, unwrap } from "@/lib/api";

type Watchlist = {
  id: string;
  name: string;
  description: string;
  countries: string[];
  bbox: number[] | null;
  enabled: boolean;
};

function WatchlistsView() {
  const params = useSearchParams();
  const selected = params.get("id");
  const client = useQueryClient();
  const [name, setName] = useState("");
  const [countries, setCountries] = useState("DZ");
  const [bbox, setBbox] = useState("-17,19,12,38");
  const [categories, setCategories] = useState("");
  const [keywords, setKeywords] = useState("");
  const [combine, setCombine] = useState("or");
  const matches = useQuery({
    queryKey: ["watchlist-matches", selected],
    enabled: !!selected,
    queryFn: async () => {
      const response = await fetch(`${API_BASE}/watchlists/${selected}/matches`);
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<{ id: string; title: string; category: string; country_code: string | null }[]>;
    },
  });
  const list = useQuery({
    queryKey: ["watchlists"],
    queryFn: () => unwrap(api.GET("/watchlists" as never)) as Promise<Watchlist[]>,
  });
  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/watchlists" as never, {
          body: {
            name,
            countries: countries.split(",").map((c) => c.trim().toUpperCase()).filter(Boolean),
            bbox: bbox.split(",").map(Number),
            categories: categories.split(",").map((item) => item.trim()).filter(Boolean),
            keywords: keywords.split(",").map((item) => item.trim()).filter(Boolean),
            rules: [{ op: combine, clauses: ["country", "zone", "category", "keyword"] }],
            description: "Zone dessinée depuis la watchlist",
          },
        } as never),
      ),
    onSuccess: (created) => {
      const id = (created as { id?: string }).id;
      setName("");
      if (id) window.history.replaceState(null, "", `/watchlists?id=${id}`);
      void client.invalidateQueries({ queryKey: ["watchlists"] });
    },
  });

  return (
    <div className="grid h-full min-h-0 grid-cols-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(0,320px)_minmax(0,1fr)]">
      <Panel title="Nouvelle watchlist">
        <form
          className="space-y-2 p-3 text-xs"
          onSubmit={(e) => {
            e.preventDefault();
            create.mutate();
          }}
        >
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Nom" className="w-full rounded-md border border-line bg-raised px-2 py-1" />
          <input value={countries} onChange={(e) => setCountries(e.target.value)} placeholder="Pays ISO2" className="w-full rounded-md border border-line bg-raised px-2 py-1" />
          <label className="block text-faint">
            Zone (ouest,sud,est,nord)
            <input value={bbox} onChange={(e) => setBbox(e.target.value)} className="mt-1 w-full rounded-md border border-line bg-raised px-2 py-1 font-mono" />
          </label>
          <input value={categories} onChange={(e) => setCategories(e.target.value)} placeholder="Catégories, séparées par des virgules" className="w-full rounded-md border border-line bg-raised px-2 py-1" />
          <input value={keywords} onChange={(e) => setKeywords(e.target.value)} placeholder="Mots-clés" className="w-full rounded-md border border-line bg-raised px-2 py-1" />
          <label className="block text-faint">
            Combinaison
            <select value={combine} onChange={(e) => setCombine(e.target.value)} className="mt-1 w-full rounded-md border border-line bg-raised px-2 py-1">
              <option value="or">OU : un critère suffit</option>
              <option value="and">ET : tous les critères renseignés</option>
            </select>
          </label>
          <Button tone="primary" type="submit" disabled={!name || create.isPending}>
            Créer
          </Button>
        </form>
      </Panel>
      <div className="min-h-0 space-y-3 overflow-y-auto">
      {selected && <LivingBriefPanel id={selected} />}
      <Panel title="Watchlists">
        {selected && (
          <div className="border-b border-line p-3 text-xs">
            <p className="mb-1 text-muted">Événements retenus par les règles de cette watchlist</p>
            {matches.isLoading && <p className="text-faint">Lecture des événements…</p>}
            {matches.isSuccess && matches.data.length === 0 && <p className="text-faint">Aucun événement récent ne correspond aux pays, à la zone et aux catégories de cette watchlist.</p>}
            {(matches.data ?? []).map((event) => (
              <a key={event.id} href={`/events?event=${event.id}`} className="block text-cyan hover:underline">
                {event.country_code ?? "—"} · {event.title}
              </a>
            ))}
          </div>
        )}
        <ul className="space-y-2 p-3">
          {(list.data ?? []).map((w) => (
            <li key={w.id} className={`rounded-lg border p-3 text-sm ${selected === w.id ? "border-cyan" : "border-line"}`}>
              <div className="flex items-center gap-2">
                <a href={`/watchlists?id=${w.id}`} className="hover:text-cyan">{w.name}</a>
                <Badge tone={w.enabled ? "green" : "muted"}>{w.enabled ? "active" : "pause"}</Badge>
              </div>
              <p className="text-xs text-muted">{w.description}</p>
              <p className="font-mono text-[11px] text-faint">{w.countries.join(" · ") || "zones"}</p>
            </li>
          ))}
        </ul>
      </Panel>
      </div>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <WatchlistsView />
    </Suspense>
  );
}
