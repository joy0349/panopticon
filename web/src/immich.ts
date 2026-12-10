/** Immich as the browser reaches it; set VITE_IMMICH_URL when building (empty links to a path on this site, which only works if Immich is served there). */
const IMMICH = ((import.meta as unknown as { env?: Record<string, string> }).env?.VITE_IMMICH_URL ?? "").replace(/\/$/, "");

/** A library photo opened in Immich. */
export const inImmich = (asset: string) => `${IMMICH}/photos/${encodeURIComponent(asset)}`;
