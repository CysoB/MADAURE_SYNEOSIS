import { Activity, Globe2, LayoutDashboard, ListTree, Network, Radar, Settings2 } from "lucide-react";

export const NAV = [
  { href: "/", label: "Command Center", icon: LayoutDashboard, key: "1" },
  { href: "/map", label: "Carte et chronologie", icon: Globe2, key: "2" },
  { href: "/events", label: "Événements", icon: ListTree, key: "3" },
  { href: "/graph", label: "Graphe", icon: Network, key: "4" },
  { href: "/sources", label: "Sources", icon: Radar, key: "5" },
  { href: "/admin", label: "Administration", icon: Settings2, key: "6" },
] as const;

export const LiveIcon = Activity;
