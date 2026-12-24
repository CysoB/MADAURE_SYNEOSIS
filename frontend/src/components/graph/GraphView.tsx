"use client";

import Graph from "graphology";
import forceAtlas2 from "graphology-layout-forceatlas2";
import FA2Layout from "graphology-layout-forceatlas2/worker";
import { useReducedMotion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import Sigma from "sigma";

import type { GraphOut } from "@/lib/api";
import { formatUtc } from "@/lib/format";
import { ENTITY_TYPES, RELATION_TYPES, category } from "@/lib/taxonomy";

const EDGE_COLORS: Record<string, string> = {
  participant_in: "rgba(34,211,238,0.45)",
  located_in: "rgba(16,185,129,0.45)",
  co_mentioned: "rgba(139,92,246,0.28)",
  stance: "rgba(244,63,94,0.7)",
  related_event: "rgba(245,158,11,0.5)",
  claim: "rgba(230,237,247,0.45)",
};

type Hover =
  | { kind: "node"; label: string; type: string; detail: string }
  | { kind: "edge"; label: string; type: string; detail: string }
  | null;

export function GraphView({ data, focus, onFocus, hideNoise = false }: {
  data: GraphOut;
  focus: string | null;
  onFocus: (id: string, kind: "entity" | "event") => void;
  hideNoise?: boolean;
}) {
  const container = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<Hover>(null);
  const reduced = useReducedMotion();
  const onFocusRef = useRef(onFocus);
  useEffect(() => {
    onFocusRef.current = onFocus;
  }, [onFocus]);

  useEffect(() => {
    const host = container.current;
    if (!host) return;
    const graph = new Graph({ multi: true, type: "directed" });
    const n = data.nodes.length;
    data.nodes.forEach((node, i) => {
      const angle = (2 * Math.PI * i) / Math.max(n, 1);
      const color =
        node.kind === "event" ? category(node.type).color : (ENTITY_TYPES[node.type]?.color ?? "#94A3B8");
      const mentions = Number(node.attributes.mentions ?? 1);
      graph.addNode(node.id, {
        x: node.id === focus ? 0 : Math.cos(angle) * 10 + Math.random(),
        y: node.id === focus ? 0 : Math.sin(angle) * 10 + Math.random(),
        size: node.id === focus ? 14 : node.kind === "event" ? 6 : Math.min(4 + Math.log2(1 + mentions) * 2, 12),
        label: node.label.length > 48 ? `${node.label.slice(0, 46)}…` : node.label,
        color,
        kind: node.kind,
        nodeType: node.type,
        attrs: node.attributes,
      });
    });
    for (const e of data.edges) {
      if (!graph.hasNode(e.source) || !graph.hasNode(e.target)) continue;
      if (hideNoise && (e.type === "co_mentioned" || e.type === "claim")) continue;
      const directed = e.type === "participant_in" || e.type === "located_in" || e.type === "related_event";
      graph.addEdgeWithKey(e.id, e.source, e.target, {
        size: Math.min(0.4 + (e.weight || 0.2) * 1.4, 6),
        type: directed ? "arrow" : "line",
        color: EDGE_COLORS[e.type] ?? "rgba(148,163,184,0.4)",
        relation: e.type,
        evidence: `${e.claim_ids.length} assertion(s) · ${e.epistemic_status} · valide ${e.valid_from ? formatUtc(e.valid_from) : "date inconnue"} · enregistré ${formatUtc(e.recorded_from)}`,
        label: e.label,
      });
    }
    // Size by degree centrality: how many nodes this one is linked to, among those shown.
    const degrees = graph.mapNodes((node) => graph.neighbors(node).length);
    const top = Math.max(1, ...degrees);
    graph.forEachNode((node) => {
      const centrality = graph.neighbors(node).length / top;
      graph.mergeNodeAttributes(node, { size: 3 + 11 * Math.sqrt(centrality), forceLabel: node === focus });
    });
    let near: Set<string> | null = null; // hovered node and its neighbours
    let renderer: Sigma | null = null;
    let layout: FA2Layout | null = null;
    let stop: ReturnType<typeof setTimeout> | undefined;
    let dead = false;

    const mount = () => {
      if (dead || renderer) return;
      if (host.offsetWidth < 2 || host.offsetHeight < 2) return;
      renderer = new Sigma(graph, host, {
        allowInvalidContainer: true,
        renderEdgeLabels: false,
        enableEdgeEvents: true,
        labelColor: { color: "#C7D2E3" },
        labelFont: "var(--font-geist-sans)",
        labelSize: 11,
        labelDensity: 0.5,
        labelGridCellSize: 140,
        labelRenderedSizeThreshold: 7,
        nodeReducer: (node, a) => {
          if (!near) return a;
          return near.has(node) ? { ...a, forceLabel: true, zIndex: 1 } : { ...a, color: "#243247", label: "" };
        },
        edgeReducer: (edge, a) => {
          if (!near) return a;
          const [from, to] = graph.extremities(edge);
          return near.has(from) && near.has(to) ? a : { ...a, hidden: true };
        },
        defaultEdgeColor: "rgba(148,163,184,0.3)",
        defaultEdgeType: "line",
      });
      bind(renderer);
      if (graph.order > 1) {
        const settings = { ...forceAtlas2.inferSettings(graph), slowDown: 4 };
        if (reduced) {
          forceAtlas2.assign(graph, { iterations: 200, settings });
        } else {
          layout = new FA2Layout(graph, { settings });
          layout.start();
          stop = setTimeout(() => layout?.stop(), 2500);
        }
      }
    };

    const bind = (renderer: Sigma) => {
    renderer.on("enterNode", ({ node }) => {
      const a = graph.getNodeAttributes(node);
      near = new Set([node, ...graph.neighbors(node)]);
      renderer.refresh({ skipIndexation: true });
      setHover({
        kind: "node",
        label: a.label as string,
        type: a.kind === "event" ? category(a.nodeType as string).label : (ENTITY_TYPES[a.nodeType as string]?.label ?? String(a.nodeType)),
        detail: a.kind === "event"
          ? `Événement · ${String((a.attrs as Record<string, unknown>).confirmation_level ?? "")}`
          : `${(a.attrs as Record<string, unknown>).qid ?? "entité locale"} · ${(a.attrs as Record<string, unknown>).mentions ?? 0} mention(s)`,
      });
    });
    renderer.on("enterEdge", ({ edge }) => {
      const a = graph.getEdgeAttributes(edge);
      setHover({
        kind: "edge",
        label: (a.label as string | null) ?? RELATION_TYPES[a.relation as string] ?? String(a.relation),
        type: RELATION_TYPES[a.relation as string] ?? String(a.relation),
        detail: a.evidence as string,
      });
    });
    renderer.on("leaveNode", () => {
      near = null;
      renderer.refresh({ skipIndexation: true });
      setHover(null);
    });
    renderer.on("leaveEdge", () => setHover(null));
    renderer.on("clickNode", ({ node }) => onFocusRef.current(node, graph.getNodeAttribute(node, "kind") as "entity" | "event"));
    };

    mount();
    const observer = new ResizeObserver(() => {
      if (!renderer) {
        mount();
        return;
      }
      if (host.offsetWidth > 1 && host.offsetHeight > 1) renderer.resize();
    });
    observer.observe(host);
    return () => {
      dead = true;
      observer.disconnect();
      clearTimeout(stop);
      layout?.kill();
      renderer?.kill();
    };
  }, [data, focus, hideNoise, reduced]);

  return (
    <div className="absolute inset-0 min-h-[280px] min-w-[240px]">
      <div ref={container} className="h-full w-full" />
      <div className="panel pointer-events-none absolute bottom-3 left-3 space-y-0.5 px-2 py-1 text-[10px] text-muted">
        <p>Couleurs : personne cyan, organisation violet, groupe armé rose, lieu vert, événement selon la catégorie.</p>
        <p>Flèche : participe, situé, événement lié. Épaisseur : poids enregistré de la relation.</p>
        <p>Taille : nombre de liens affichés. Survol : seuls les voisins restent visibles.</p>
        <p>La proximité visuelle n&apos;est pas une relation.</p>
      </div>
      {hover && (
        <div className="panel pointer-events-none absolute top-3 right-3 max-w-xs px-3 py-2 text-xs">
          <p className="font-medium">{hover.label}</p>
          <p className="text-muted">{hover.type}</p>
          <p className="mt-1 font-mono text-[10px] text-faint">{hover.detail}</p>
        </div>
      )}
    </div>
  );
}
