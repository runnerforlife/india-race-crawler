// POST {kind:"tip", name, url, note?, contact?} from a runner pointing at a race we're missing, or
// POST {kind:"organiser", name, url, contact, details:{...}} with the organiser's full details.
// Each one is saved to race_submissions for Nash to review, and emailed to the review inbox when mail is set up.
import { cors, db, esc, json, layout, send } from "../_shared/mail.ts";

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const URL_RE = /^https?:\/\/[^\s.]+\.[^\s]+$/i;
const PER_HOUR = 10;

const str = (v: unknown, max: number) => String(v ?? "").trim().slice(0, max);
const isoDate = (v: unknown) => (typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : null);

/** Organiser details, kept to the fields the form sends and sane sizes. */
function cleanDetails(d: unknown): Record<string, unknown> {
  if (!d || typeof d !== "object") return {};
  const o = d as Record<string, unknown>;
  const nums = (a: unknown, n: number) => (Array.isArray(a) ? a.map(Number).filter((x) => x > 0 && x < 1000).slice(0, n) : []);
  const out: Record<string, unknown> = {
    organiser: str(o.organiser, 120) || null,
    terrain: o.terrain === "trail" ? "trail" : o.terrain === "road" ? "road" : null,
    start: isoDate(o.start),
    end: isoDate(o.end),
    city: str(o.city, 80) || null,
    state: str(o.state, 60) || null,
    distancesKm: nums(o.distancesKm, 12),
    regClose: isoDate(o.regClose),
    elevationGainM: Number(o.elevationGainM) > 0 && Number(o.elevationGainM) < 15000 ? Math.round(Number(o.elevationGainM)) : null,
    itraPoints: Number(o.itraPoints) >= 1 && Number(o.itraPoints) <= 6 ? Number(o.itraPoints) : null,
    cutoffs: Array.isArray(o.cutoffs)
      ? o.cutoffs.slice(0, 12).map((c) => ({ km: Number((c as any)?.km) || null, hours: Number((c as any)?.hours) || null })).filter((c) => c.hours)
      : [],
    qualifiers: Array.isArray(o.qualifiers) ? o.qualifiers.filter((q) => q === "comrades" || q === "boston") : [],
    utmbIndex: o.utmbIndex === "yes" ? "yes" : null,
    courseCert: o.courseCert === "AIMS" ? "AIMS" : null,
    imageUrl: URL_RE.test(str(o.imageUrl, 500)) ? str(o.imageUrl, 500) : null,
  };
  return Object.fromEntries(Object.entries(out).filter(([, v]) => v !== null && !(Array.isArray(v) && !v.length)));
}

async function ipHash(req: Request) {
  const ip = (req.headers.get("x-forwarded-for") ?? "").split(",")[0].trim() || "unknown";
  const salt = (Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "").slice(-16);
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(salt + ip));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: cors });
  if (req.method !== "POST") return json({ error: "POST only" }, 405);
  let body: Record<string, unknown>;
  try {
    body = await req.json();
  } catch {
    return json({ error: "Send JSON." }, 400);
  }
  if (body.website) return json({ status: "received" }); // honeypot: bots fill every field

  const kind = body.kind === "organiser" ? "organiser" : "tip";
  const name = str(body.name, 160);
  const url = str(body.url, 500);
  const contact = str(body.contact, 254).toLowerCase();
  const note = str(body.note, 2000);
  if (name.length < 3) return json({ error: "Please add the race name." }, 400);
  if (!URL_RE.test(url)) return json({ error: "The website should be a full link, starting with https://" }, 400);
  if (contact && !EMAIL.test(contact)) return json({ error: "That email address doesn't look right." }, 400);
  if (kind === "organiser" && !contact) return json({ error: "Organisers, please add an email so we can check details with you." }, 400);
  const details = kind === "organiser" ? cleanDetails(body.details) : {};
  if (note) details.note = note;

  const sb = db();
  const ip_hash = await ipHash(req);
  const { count } = await sb.from("race_submissions").select("id", { count: "exact", head: true })
    .eq("ip_hash", ip_hash).gte("created_at", new Date(Date.now() - 36e5).toISOString());
  if ((count ?? 0) >= PER_HOUR) return json({ error: "Thanks, that's a lot of races at once. Please send the rest in an hour." }, 429);

  const ins = await sb.from("race_submissions").insert({ kind, name, url, contact: contact || null, details, ip_hash }).select("id").single();
  if (ins.error) {
    console.error(ins.error);
    return json({ error: "Couldn't save that. Please try again." }, 500);
  }

  // Tell the review inbox. A mail problem never loses the submission: it's already saved.
  const { data: cfg } = await sb.from("app_config").select("value").eq("key", "review_email").maybeSingle();
  const to = Deno.env.get("REVIEW_EMAIL") ?? cfg?.value ?? Deno.env.get("GMAIL_USER");
  if (to) {
    const rows = Object.entries({ Website: url, From: contact || "Not given", ...details })
      .map(([k, v]) => `<tr><td style="padding:4px 12px 4px 0;color:#6b6c72;vertical-align:top">${esc(k)}</td><td style="padding:4px 0">${esc(typeof v === "object" ? JSON.stringify(v) : v)}</td></tr>`)
      .join("");
    try {
      await send(
        to,
        `${kind === "organiser" ? "Organiser" : "Runner tip"}: ${name}`,
        layout(name, `<table role="presentation" style="font-size:15px;line-height:1.45">${rows}</table>`,
          `Submission #${ins.data.id}, saved in race_submissions for review.`),
        `${name}\n${url}\nFrom: ${contact || "not given"}\n${JSON.stringify(details, null, 2)}\n\nSubmission #${ins.data.id}`,
      );
    } catch (e) {
      console.error("review mail", e);
    }
  }
  return json({ status: "received", id: ins.data.id });
});
