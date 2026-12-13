"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { Badge, Button, Panel } from "@/components/ui/primitives";
import { api, unwrap } from "@/lib/api";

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
    <div className="grid h-full grid-cols-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[320px_1fr]">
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
          <Button tone="primary" type="submit" disabled={!name || create.isPending}>
            Créer
          </Button>
        </form>
      </Panel>
      <Panel title="Watchlists">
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
  );
}

export default function Page() {
  return (
    <Suspense>
      <WatchlistsView />
    </Suspense>
  );
}
