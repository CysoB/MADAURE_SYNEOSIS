"use client";

import { useQuery } from "@tanstack/react-query";
import { Command } from "cmdk";
import { Dialog } from "radix-ui";
import { useRouter } from "next/navigation";
import { useDeferredValue, useState } from "react";

import { api, unwrap } from "@/lib/api";
import { CORPUS_START } from "@/lib/corpus";
import { useUi } from "@/lib/store";
import { CATEGORIES, ENTITY_TYPES } from "@/lib/taxonomy";

import { NAV } from "./nav";

export function CommandPalette() {
  const open = useUi((s) => s.paletteOpen);
  const setOpen = useUi((s) => s.setPaletteOpen);
  const setQuestionOpen = useUi((s) => s.setQuestionOpen);
  const router = useRouter();
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());

  const entities = useQuery({
    queryKey: ["palette-entities", q],
    enabled: open && q.length >= 2,
    queryFn: () => unwrap(api.GET("/entities", { params: { query: { q, limit: 8 } } })),
  });
  const events = useQuery({
    queryKey: ["palette-events", q],
    enabled: open && q.length >= 2,
    queryFn: () => unwrap(api.GET("/events", { params: { query: { q, limit: 6 } } })),
  });

  const go = (href: string) => {
    setOpen(false);
    setSearch("");
    router.push(href);
  };

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-bg/70 backdrop-blur-sm" />
        <Dialog.Content className="panel fixed top-[18vh] left-1/2 z-50 w-[min(620px,92vw)] -translate-x-1/2 border-line-strong bg-surface-solid/95 shadow-2xl">
          <Dialog.Title className="sr-only">Palette de commandes</Dialog.Title>
          <Command shouldFilter={false} label="Palette de commandes">
            <Command.Input
              value={search}
              onValueChange={setSearch}
              placeholder="Page, entité, événement…"
              className="w-full border-b border-line bg-transparent px-4 py-3 text-sm placeholder:text-faint focus:outline-none"
            />
            <Command.List className="max-h-[50vh] overflow-y-auto p-2 text-sm">
              <Command.Empty className="px-2 py-4 text-center text-muted">Aucun résultat.</Command.Empty>
              <Command.Group heading="Pages" className="text-[11px] text-faint">
                {NAV.filter((n) => n.label.toLowerCase().includes(search.toLowerCase())).map((n) => (
                  <Command.Item
                    key={n.href}
                    onSelect={() => go(n.href)}
                    className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-fg data-[selected=true]:bg-cyan/10"
                  >
                    <n.icon className="size-4 text-muted" /> {n.label}
                  </Command.Item>
                ))}
                <Command.Item
                  onSelect={() => {
                    setOpen(false);
                    setQuestionOpen(true);
                  }}
                  className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-fg data-[selected=true]:bg-cyan/10"
                >
                  Poser une question…
                </Command.Item>
              </Command.Group>
              <Command.Group heading="Catégories depuis septembre 2026" className="text-[11px] text-faint">
                {Object.entries(CATEGORIES).map(([key, value]) => (
                  <Command.Item
                    key={key}
                    onSelect={() => go(`/map?cat=${key}&from=${encodeURIComponent(CORPUS_START.toISOString())}`)}
                    className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-fg data-[selected=true]:bg-cyan/10"
                  >
                    <span className="size-2 rounded-full" style={{ background: value.color }} />
                    {value.label}
                  </Command.Item>
                ))}
              </Command.Group>
              {!!entities.data?.items.length && (
                <Command.Group heading="Entités" className="text-[11px] text-faint">
                  {entities.data.items.map((e) => (
                    <Command.Item
                      key={e.id}
                      onSelect={() => go(`/graph?entity=${e.id}`)}
                      className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-fg data-[selected=true]:bg-cyan/10"
                    >
                      <span
                        className="size-2 rounded-full"
                        style={{ background: ENTITY_TYPES[e.type]?.color ?? "#94A3B8" }}
                      />
                      {e.name}
                      <span className="ml-auto font-mono text-[10px] text-faint">{e.qid ?? e.type}</span>
                    </Command.Item>
                  ))}
                </Command.Group>
              )}
              {!!events.data?.items.length && (
                <Command.Group heading="Événements" className="text-[11px] text-faint">
                  {events.data.items.map((e) => (
                    <Command.Item
                      key={e.id}
                      onSelect={() => go(`/events?event=${e.id}`)}
                      className="rounded-md px-2 py-1.5 text-sm text-fg data-[selected=true]:bg-cyan/10"
                    >
                      <span className="line-clamp-1">{e.title}</span>
                    </Command.Item>
                  ))}
                </Command.Group>
              )}
            </Command.List>
          </Command>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
