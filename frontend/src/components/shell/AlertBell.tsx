"use client";

import { useQuery } from "@tanstack/react-query";
import { Bell } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef } from "react";
import { toast } from "sonner";

import { api, unwrap } from "@/lib/api";

type AlertPage = {
  open: number;
  items: { id: string; severity: string; title: string }[];
};

/** Header bell: open-alert count, and a toast the first time a critical alert appears. */
export function AlertBell({ collapsed = false }: { collapsed?: boolean }) {
  const seen = useRef(new Set<string>());
  const alerts = useQuery({
    queryKey: ["shell-alerts"],
    queryFn: () => unwrap(api.GET("/alerts" as never)) as Promise<AlertPage>,
    refetchInterval: 15_000,
  });
  useEffect(() => {
    for (const item of alerts.data?.items ?? []) {
      if (item.severity !== "critical" || seen.current.has(item.id)) continue;
      seen.current.add(item.id);
      toast.error(item.title, { description: "Alerte critique" });
    }
  }, [alerts.data]);
  const open = alerts.data?.open ?? 0;
  return (
    <Link
      href="/alerts"
      title={`${open} alerte(s) ouverte(s)`}
      className="relative flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-muted hover:text-fg"
    >
      <Bell className={`size-4 shrink-0 ${open > 0 ? "animate-pulse text-amber" : ""}`} />
      {!collapsed && <span className="truncate">Alertes</span>}
      {open > 0 && (
        <span className={`${collapsed ? "absolute -top-1 -right-1" : "ml-auto"} rounded-full bg-amber/20 px-1.5 font-mono text-[10px] text-amber`}>{open}</span>
      )}
    </Link>
  );
}
