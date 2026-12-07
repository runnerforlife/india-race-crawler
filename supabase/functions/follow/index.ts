// POST {email, race:{id,name}} or {email, filter:{terrain,dist,more,q}}: follow a race or a filter.
// New addresses get one confirmation email first (double opt-in); nothing else is sent until confirmed.
import { button, cors, db, esc, FN_URL, json, layout, send, SITE_URL } from "../_shared/mail.ts";
import { cleanFilter, filterLabel, matches, openRaces } from "../_shared/races.ts";

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const MAX_FOLLOWS = 40;
const CONFIRM_GAP_MS = 10 * 60e3;

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: cors });
  if (req.method !== "POST") return json({ error: "POST only" }, 405);
  let body: Record<string, unknown>;
  try {
    body = await req.json();
  } catch {
    return json({ error: "Send JSON." }, 400);
  }
  if (body.website) return json({ status: "confirm_sent" }); // honeypot: bots fill every field
  const email = String(body.email || "").trim().toLowerCase();
  if (!EMAIL.test(email) || email.length > 254) return json({ error: "That email address doesn't look right." }, 400);

  const race = body.race as { id?: unknown; name?: unknown } | undefined;
  const filter = cleanFilter(body.filter);
  let follow: Record<string, unknown>;
  const races = await openRaces();
  if (race && typeof race.id === "string") {
    const r = races.find((x) => x.id === race.id);
    if (!r) return json({ error: "That race is no longer open for entry." }, 400);
    follow = { kind: "race", race_id: r.id, race_name: r.name, label: r.name };
  } else if (filter) {
    follow = { kind: "filter", filter, label: filterLabel(filter) };
  } else {
    return json({ error: "Pick a race, or set at least one filter first." }, 400);
  }

  const sb = db();
  let { data: sub } = await sb.from("subscribers").select("*").eq("email", email).maybeSingle();
  if (!sub) {
    const ins = await sb.from("subscribers").insert({ email }).select("*").single();
    sub = ins.data ?? (await sb.from("subscribers").select("*").eq("email", email).maybeSingle()).data; // two requests at once
    if (!sub) return json({ error: "Couldn't save that. Please try again." }, 500);
  }
  const { count } = await sb.from("follows").select("id", { count: "exact", head: true }).eq("subscriber_id", sub.id);
  if ((count ?? 0) >= MAX_FOLLOWS) return json({ error: `You already follow ${MAX_FOLLOWS} races and searches.` }, 400);

  let followId: string | null = null;
  if (follow.kind === "race") {
    const { data: existing } = await sb.from("follows").select("id").eq("subscriber_id", sub.id).eq("race_id", follow.race_id).maybeSingle();
    followId = existing?.id ?? null;
  }
  if (!followId) {
    const ins = await sb.from("follows").insert({ ...follow, subscriber_id: sub.id }).select("id").single();
    if (ins.error) return json({ error: "Couldn't save that. Please try again." }, 500);
    followId = ins.data.id;
    if (follow.kind === "filter") {
      // races already listed today are not "new": only races that appear later trigger an alert
      const rows = races.filter((r) => matches(r, filter!)).map((r) => ({ follow_id: followId, race_id: r.id, kind: "baseline" }));
      if (rows.length) await sb.from("sent_alerts").insert(rows);
    }
  }

  if (sub.confirmed_at) return json({ status: "following", label: follow.label });

  const last = sub.confirm_sent_at ? Date.parse(sub.confirm_sent_at) : 0;
  if (Date.now() - last > CONFIRM_GAP_MS) {
    const link = `${FN_URL}/manage?confirm=${sub.confirm_token}`;
    const what = follow.kind === "race"
      ? `<p style="margin:0 0 16px;font-size:16px;line-height:1.5">You asked to follow <b>${esc(follow.label)}</b>. We'll email you a week before entries close, and again the day before.</p>`
      : `<p style="margin:0 0 16px;font-size:16px;line-height:1.5">You asked for alerts on <b>${esc(follow.label)}</b>. We'll email you when a new race matches, and a week before entries close for races that match.</p>`;
    try {
      await send(
        email,
        "Confirm your mynextrun alerts",
        layout("Confirm your email", what + button(link, "Confirm alerts") +
          `<p style="margin:16px 0 0;font-size:14px;color:#6b6c72">If you didn't ask for this, ignore this email and you won't hear from us.</p>`,
          `mynextrun · <a href="${esc(SITE_URL)}" style="color:#6b6c72">${esc(SITE_URL.replace(/^https?:\/\//, ""))}</a>`),
        `Confirm your mynextrun alerts for ${follow.label}: ${link}\n\nIf you didn't ask for this, ignore this email.`,
      );
      await sb.from("subscribers").update({ confirm_sent_at: new Date().toISOString() }).eq("id", sub.id);
    } catch (e) {
      console.error(e);
      return json({ error: "Saved, but the confirmation email couldn't be sent. Please try again later." }, 502);
    }
  }
  return json({ status: "confirm_sent", label: follow.label });
});
