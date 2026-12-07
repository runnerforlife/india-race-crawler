// Races and filters, matching the calendar page's rules exactly (open for entry, terrain, distance, details, search).

export type Race = {
  id: string; name: string; start: string; end?: string | null; city?: string | null; state?: string | null;
  organiser?: string | null; terrain?: string; distancesKm?: number[]; regClose?: string | null;
  regCloseConfirmed?: boolean; regStatus?: string; url?: string; regUrl?: string | null;
  elevationGainM?: number; itraPoints?: number; utmbIndex?: string; qualifiers?: string[];
};
export type Filter = { terrain?: string; dist?: string[]; more?: string[]; q?: string };
export type OpenRace = Race & { close: string; left: number; estimated: boolean };

// races.json is written by scripts/build_site.py next to the page, so alerts see exactly the races the site lists
const EVENTS_URL = Deno.env.get("EVENTS_URL") ??
  `${(Deno.env.get("SITE_URL") ?? "https://mynextrun.vercel.app").replace(/\/$/, "")}/races.json`;
const DAY = 864e5;
const EST: Record<string, number> = { road: 2, trail: 7 };

export function todayIST(): string {
  return new Date(Date.now() + 5.5 * 36e5).toISOString().slice(0, 10);
}
const addDays = (iso: string, n: number) => new Date(Date.parse(iso + "T00:00:00Z") + n * DAY).toISOString().slice(0, 10);
const daysBetween = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / DAY);

export const tidy = (n: string) => String(n || "").replace(/\s*[-|–]?\s*\b20\d\d\b\s*/g, " ").replace(/\s+/g, " ").trim();

/** Races you can still enter today, the way the page lists them. */
export async function openRaces(today = todayIST()): Promise<OpenRace[]> {
  const res = await fetch(EVENTS_URL, { headers: { "User-Agent": "mynextrun-alerts" } });
  if (!res.ok) throw new Error(`events.json: HTTP ${res.status}`);
  const all = (await res.json()) as Race[];
  const out: OpenRace[] = [];
  for (const e of all) {
    if (!e.id || !e.start || e.start <= today) continue;
    const terrain = e.terrain === "trail" ? "trail" : "road";
    const estimated = !e.regCloseConfirmed || !e.regClose;
    const close = e.regClose || addDays(e.start, -EST[terrain]);
    const left = daysBetween(today, close);
    if (e.regStatus === "sold_out" || left < 0) continue;
    out.push({ ...e, terrain, distancesKm: e.distancesKm || [], close, left, estimated, name: tidy(e.name) });
  }
  return out.sort((a, b) => a.start.localeCompare(b.start));
}

const DIST: Record<string, (d: number) => boolean> = {
  "10": (d) => d <= 10, "21": (d) => d > 10 && d <= 25, "42": (d) => d > 25 && d <= 45,
  "50": (d) => d > 45 && d < 100, "100": (d) => d >= 100 && d < 160, "161": (d) => d >= 160,
};
const MORE: Record<string, (e: Race) => boolean> = {
  climb: (e) => (e.elevationGainM ?? 0) >= 1000, itra: (e) => (e.itraPoints ?? 0) > 0, utmb: (e) => !!e.utmbIndex,
  comrades: (e) => (e.qualifiers || []).includes("comrades"), boston: (e) => (e.qualifiers || []).includes("boston"),
};
export const DIST_LABEL: Record<string, string> = { "10": "Up to 10K", "21": "Half", "42": "Marathon", "50": "Ultra 50K+", "100": "100K+", "161": "100 mi+" };
export const MORE_LABEL: Record<string, string> = { climb: "1,000 m+ climb", itra: "ITRA points", utmb: "UTMB Index", comrades: "Comrades qualifier", boston: "Boston qualifier" };

export function cleanFilter(f: unknown): Filter | null {
  if (!f || typeof f !== "object") return null;
  const o = f as Record<string, unknown>;
  const out: Filter = {};
  if (o.terrain === "road" || o.terrain === "trail") out.terrain = o.terrain;
  if (Array.isArray(o.dist)) out.dist = o.dist.filter((k) => typeof k === "string" && k in DIST).slice(0, 6) as string[];
  if (Array.isArray(o.more)) out.more = o.more.filter((k) => typeof k === "string" && k in MORE).slice(0, 5) as string[];
  if (typeof o.q === "string" && o.q.trim()) out.q = o.q.trim().slice(0, 60);
  if (!out.terrain && !out.dist?.length && !out.more?.length && !out.q) return null; // "every race" is not a useful alert
  return out;
}

export function filterLabel(f: Filter): string {
  const p: string[] = [];
  if (f.terrain) p.push(f.terrain === "trail" ? "Trail" : "Road");
  if (f.dist?.length) p.push(f.dist.map((k) => DIST_LABEL[k]).join(" or "));
  if (f.more?.length) p.push(f.more.map((k) => MORE_LABEL[k]).join(", "));
  if (f.q) p.push(`“${f.q}”`);
  return p.join(" · ");
}

export function matches(e: Race, f: Filter): boolean {
  if (f.terrain && e.terrain !== f.terrain) return false;
  if (f.more?.length && !f.more.every((k) => MORE[k]?.(e))) return false;
  if (f.dist?.length && !f.dist.some((k) => (e.distancesKm || []).some(DIST[k]))) return false;
  if (f.q) {
    const t = [e.name, e.city, e.state, e.organiser].join(" ").toLowerCase();
    if (!f.q.toLowerCase().split(/\s+/).every((w) => t.includes(w))) return false;
  }
  return true;
}
