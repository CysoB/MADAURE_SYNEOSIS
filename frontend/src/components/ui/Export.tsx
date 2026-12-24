"use client";

import { useMutation } from "@tanstack/react-query";
import { FileDown } from "lucide-react";
import { toast } from "sonner";

import { API_BASE } from "@/lib/api";

import { Button } from "./primitives";

type Kind = "investigation" | "brief" | "watchlist" | "country";

/** Downloads a deliverable. Its text went through the assertion control on the server. */
export function ExportButtons({ kind, id, version }: { kind: Kind; id: string; version?: number }) {
  const run = useMutation({
    mutationFn: async (format: "docx" | "pdf") => {
      const query = new URLSearchParams({ format, ...(version ? { version: String(version) } : {}) });
      const response = await fetch(`${API_BASE}/exports/${kind}/${encodeURIComponent(id)}?${query}`);
      if (!response.ok) {
        throw new Error(response.status === 404 ? "Rien à exporter pour le moment." : `Export impossible (${response.status})`);
      }
      const name = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "")?.[1];
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = name ?? `synoesis-${kind}.${format}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 5_000);
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <span className="inline-flex gap-1">
      {(["docx", "pdf"] as const).map((format) => (
        <Button key={format} tone="ghost" disabled={run.isPending} onClick={() => run.mutate(format)} aria-label={`Exporter en ${format.toUpperCase()}`}>
          <FileDown className="size-3.5" /> {format.toUpperCase()}
        </Button>
      ))}
    </span>
  );
}
