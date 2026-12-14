import {
  Activity,
  Bell,
  Binoculars,
  Globe2,
  LayoutDashboard,
  ListTree,
  Network,
  Hexagon,
  Radar,
  GitCompare,
  Newspaper,
  Settings2,
  Shield,
} from "lucide-react";

export const NAV_EN: Record<(typeof NAV)[number]["href"], string> = {
  "/": "Command Center",
  "/dashboard": "Dashboard",
  "/map": "Map and timeline",
  "/events": "Events",
  "/graph": "Graph",
  "/hypergraph": "Hypergraph",
  "/correlations": "Correlations",
  "/media": "Media",
  "/investigations": "Investigations",
  "/prospective": "Foresight",
  "/watchlists": "Watchlists",
  "/alerts": "Alerts",
  "/sources": "Sources",
  "/admin": "Administration",
};

export const NAV = [
  { href: "/", label: "Command Center", icon: LayoutDashboard, key: "1" },
  { href: "/dashboard", label: "Tableau de bord", icon: LayoutDashboard, key: "" },
  { href: "/map", label: "Carte et chronologie", icon: Globe2, key: "2" },
  { href: "/events", label: "Événements", icon: ListTree, key: "3" },
  { href: "/graph", label: "Graphe", icon: Network, key: "4" },
  { href: "/hypergraph", label: "Hypergraphe", icon: Hexagon, key: "" },
  { href: "/correlations", label: "Corrélations", icon: GitCompare, key: "" },
  { href: "/media", label: "Médias", icon: Newspaper, key: "" },
  { href: "/investigations", label: "Investigations", icon: Shield, key: "5" },
  { href: "/prospective", label: "Prospective", icon: Binoculars, key: "6" },
  { href: "/watchlists", label: "Watchlists", icon: Bell, key: "7" },
  { href: "/alerts", label: "Alertes", icon: Bell, key: "8" },
  { href: "/sources", label: "Sources", icon: Radar, key: "9" },
  { href: "/admin", label: "Administration", icon: Settings2, key: "0" },
] as const;

export const LiveIcon = Activity;
