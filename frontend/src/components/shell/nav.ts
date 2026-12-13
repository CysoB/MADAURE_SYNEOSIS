import {
  Activity,
  Bell,
  Binoculars,
  Globe2,
  LayoutDashboard,
  ListTree,
  Network,
  Radar,
  Settings2,
  Shield,
} from "lucide-react";

export const NAV = [
  { href: "/", label: "Command Center", icon: LayoutDashboard, key: "1" },
  { href: "/map", label: "Carte et chronologie", icon: Globe2, key: "2" },
  { href: "/events", label: "Événements", icon: ListTree, key: "3" },
  { href: "/graph", label: "Graphe", icon: Network, key: "4" },
  { href: "/investigations", label: "Investigations", icon: Shield, key: "5" },
  { href: "/prospective", label: "Prospective", icon: Binoculars, key: "6" },
  { href: "/watchlists", label: "Watchlists", icon: Bell, key: "7" },
  { href: "/alerts", label: "Alertes", icon: Bell, key: "8" },
  { href: "/sources", label: "Sources", icon: Radar, key: "9" },
  { href: "/admin", label: "Administration", icon: Settings2, key: "0" },
] as const;

export const LiveIcon = Activity;
