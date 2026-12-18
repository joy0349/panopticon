import type { IconName } from "@blueprintjs/icons";

export interface NavEntry {
  path: string;
  label: string;
  icon: IconName;
}

export const NAV: { group: string; entries: NavEntry[] }[] = [
  { group: "Analyze", entries: [
    { path: "/", label: "Overview", icon: "dashboard" },
    { path: "/ask", label: "Ask", icon: "chat" },
    { path: "/timeline", label: "Timeline", icon: "timeline-events" },
    { path: "/patterns", label: "Patterns", icon: "pulse" },
    { path: "/analytics", label: "Analytics", icon: "chart" },
    { path: "/map", label: "Map", icon: "map" },
  ] },
  { group: "Explore", entries: [
    { path: "/people", label: "People", icon: "people" },
    { path: "/faces", label: "Face search", icon: "search-around" },
    { path: "/documents", label: "Documents", icon: "document" },
  ] },
  { group: "Life", entries: [
    { path: "/tasks", label: "Tasks", icon: "tick-circle" },
    { path: "/health", label: "Health", icon: "heart" },
    { path: "/spending", label: "Spending", icon: "dollar" },
    { path: "/transactions", label: "Transactions", icon: "th-list" },
  ] },
];

/** Getting data in and seeing what the system did: one page, kept at the foot of the menu. */
export const DATA: NavEntry = { path: "/data", label: "Data", icon: "database" };

/** Preferences, kept at the very foot of the menu. */
export const SETTINGS: NavEntry = { path: "/settings", label: "Settings", icon: "cog" };

export const DATA_TABS: { id: string; label: string; icon: IconName; old: string[] }[] = [
  { id: "sources", label: "Sources", icon: "data-lineage", old: [] },
  { id: "import", label: "Import", icon: "cloud-upload", old: ["/upload", "/inbox"] },
  { id: "access", label: "Devices & access", icon: "mobile-phone", old: ["/devices", "/access"] },
];

/** Tabs that were merged into another: their old `?tab=` values still land somewhere. */
export const TAB_ALIASES: Record<string, string> = { pipeline: "sources", upload: "import", inbox: "import", devices: "access" };
export const dataTab = (id: string | null) => DATA_TABS.find((t) => t.id === (TAB_ALIASES[id ?? ""] ?? id)) ?? DATA_TABS[0];

export function placeOf(path: string): { group: string; entry: NavEntry } | null {
  for (const { group, entries } of NAV)
    for (const entry of entries)
      if (path === entry.path || (entry.path !== "/" && path.startsWith(`${entry.path}/`))) return { group, entry };
  if (path === DATA.path) return { group: "Data", entry: DATA };
  if (path === SETTINGS.path) return { group: "Account", entry: SETTINGS };
  return null;
}
