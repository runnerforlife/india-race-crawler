// Daily run (pg_cron, 08:00 India time): one email per confirmed subscriber with anything new to say.
//   followed race:   a week before its published closing date, and again the day before
//   followed search: races that newly match, and matching races closing within a week
// Every alert is recorded in sent_alerts so it goes out once. Called with header x-cron-key = app_config.cron_key.
import { db, esc, fmt, layout, raceRow, send, SITE_URL, FN_URL, unsubscribeUrl } from "../_shared/mail.ts";
import { matches, openRaces, type Filter, type OpenRace } from "../_shared/races.ts";

type Follow = { id: string; kind: string; race_id: string | null; filter: Filter | null; label: string };
type Item = { follow: Follow; race: OpenRace; kind: string; note?: string };

Deno.serve(async (req) => {
  const sb = db();
  const { data: key } = await sb.from("app_config").select("value").eq("key", "cron_key").single();
  if (!key?.value || req.headers.get("x-cron-key") !== key.value) return new Response("forbidden", { status: 403 });
  const dry = new URL(req.url).searchParams.get("dry") === "1";

  const races = await openRaces();
  const byId = new Map(races.map((r) => [r.id, r]));
  const { data: subs } = await sb.from("subscribers").select("id,email,manage_token,follows(id,kind,race_id,filter,label)")
    .not("confirmed_at", "is", null);
  let sent = 0;
  const report: unknown[] = [];

  for (const sub of subs ?? []) {
    const follows = (sub.follows ?? []) as Follow[];
    if (!follows.length) continue;
    const { data: done } = await sb.from("sent_alerts").select("follow_id,race_id,kind").in("follow_id", follows.map((f) => f.id));
    const has = new Set((done ?? []).map((d) => `${d.follow_id}|${d.race_id}|${d.kind}`));
    const seenFor = new Set((done ?? []).map((d) => `${d.follow_id}|${d.race_id}`));
    const closing: Item[] = [], fresh: Item[] = [], record: Item[] = [];
    const alreadyListed = new Set<string>(); // a race shows once per email even if several follows match it

    for (const f of follows) {
      if (f.kind === "race") {
        const r = f.race_id ? byId.get(f.race_id) : undefined;
        if (!r || r.estimated) continue; // only published closing dates trigger reminders
        if (r.left <= 1 && !has.has(`${f.id}|${r.id}|closing_tomorrow`)) {
          const it = { follow: f, race: r, kind: "closing_tomorrow", note: r.left === 0 ? "Entries close today" : `Entries close tomorrow, ${fmt(r.close)}` };
          record.push(it, { ...it, kind: "closing_week" });
          if (!alreadyListed.has(r.id)) { closing.push(it); alreadyListed.add(r.id); }
        } else if (r.left <= 7 && !has.has(`${f.id}|${r.id}|closing_week`)) {
          const it = { follow: f, race: r, kind: "closing_week", note: `Entries close in ${r.left} days, ${fmt(r.close)}` };
          record.push(it);
          if (!alreadyListed.has(r.id)) { closing.push(it); alreadyListed.add(r.id); }
        }
      } else if (f.filter) {
        for (const r of races.filter((x) => matches(x, f.filter!))) {
          if (!seenFor.has(`${f.id}|${r.id}`)) {
            const it = { follow: f, race: r, kind: "new_race" };
            record.push(it);
            if (!alreadyListed.has(r.id)) { fresh.push(it); alreadyListed.add(r.id); }
          } else if (!r.estimated && r.left <= 7 && !has.has(`${f.id}|${r.id}|closing_week`)) {
            const it = { follow: f, race: r, kind: "closing_week", note: `Entries close in ${r.left} days, ${fmt(r.close)}` };
            record.push(it);
            if (!alreadyListed.has(r.id)) { closing.push(it); alreadyListed.add(r.id); }
          }
        }
      }
    }
    if (!closing.length && !fresh.length) continue;

    const subject = closing.length
      ? (closing.length === 1 ? `${closing[0].note}: ${closing[0].race.name}` : `${closing.length} races you follow close soon`)
      : (fresh.length === 1 ? `New race: ${fresh[0].race.name}` : `${fresh.length} new races for your alerts`);
    const searches = [...new Set(fresh.map((i) => i.follow.label))];
    let body = "";
    if (closing.length) body += `<p style="margin:0 0 6px;font-weight:600">Closing soon</p>` + closing.map((i) => raceRow(i.race, i.note)).join("");
    if (fresh.length) body += `<p style="margin:${closing.length ? "22px" : "0"} 0 6px;font-weight:600">New for ${esc(searches.join("; "))}</p>` + fresh.map((i) => raceRow(i.race)).join("");
    body += `<p style="margin:22px 0 0;font-size:14px;color:#6b6c72">Dates come from the race's own listings. Always check the race website before you pay.</p>`;
    const stop = follows.map((f) => `<a href="${esc(`${FN_URL}/manage?unfollow=${f.id}&t=${sub.manage_token}`)}" style="color:#6b6c72">Stop “${esc(f.label)}”</a>`).join(" · ");
    const footer = `You get these because you followed races on <a href="${esc(SITE_URL)}" style="color:#6b6c72">mynextrun</a>.<br>${stop}<br><a href="${esc(unsubscribeUrl(sub.manage_token))}" style="color:#6b6c72">Unsubscribe from everything</a>`;
    const text = [...closing.map((i) => `${i.note}: ${i.race.name} (${fmt(i.race.start)}) ${i.race.regUrl || i.race.url}`),
      ...fresh.map((i) => `New: ${i.race.name} (${fmt(i.race.start)}) ${i.race.url}`), "", `Unsubscribe: ${unsubscribeUrl(sub.manage_token)}`].join("\n");

    report.push({ to: sub.email.replace(/^(.).*@/, "$1…@"), closing: closing.length, fresh: fresh.length });
    if (dry) continue;
    try {
      await send(sub.email, subject, layout(closing.length ? "Entries closing soon" : "New races for you", body, footer), text, sub.manage_token);
      sent++;
      await sb.from("sent_alerts").upsert(record.map((i) => ({ follow_id: i.follow.id, race_id: i.race.id, kind: i.kind })), { ignoreDuplicates: true });
    } catch (e) {
      console.error(e);
    }
  }
  if (!dry) await sb.from("alert_runs").insert({ emails_sent: sent, note: `${races.length} open races` });
  return new Response(JSON.stringify({ races: races.length, sent, dry, report }), { headers: { "Content-Type": "application/json" } });
});
