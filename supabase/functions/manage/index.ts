// Links from emails: ?confirm=<token>, ?unsubscribe=<token> (also one-click POST), ?unfollow=<follow id>&t=<token>.
// Each redirects back to the site with ?alerts=<result> so the page can say what happened.
import { cors, db, SITE_URL } from "../_shared/mail.ts";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const back = (result: string) => new Response(null, { status: 303, headers: { ...cors, Location: `${SITE_URL}/?alerts=${result}` } });

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: cors });
  const u = new URL(req.url);
  const sb = db();
  const confirm = u.searchParams.get("confirm");
  const unsub = u.searchParams.get("unsubscribe");
  const unfollow = u.searchParams.get("unfollow");

  if (confirm && UUID.test(confirm)) {
    const { data } = await sb.from("subscribers").update({ confirmed_at: new Date().toISOString() })
      .eq("confirm_token", confirm).is("confirmed_at", null).select("id");
    if (data?.length) return back("confirmed");
    const { data: already } = await sb.from("subscribers").select("id").eq("confirm_token", confirm).maybeSingle();
    return back(already ? "confirmed" : "invalid");
  }
  if (unsub && UUID.test(unsub)) {
    const { data } = await sb.from("subscribers").delete().eq("manage_token", unsub).select("id");
    if (req.method === "POST") return new Response("ok", { headers: cors }); // one-click unsubscribe from the mail app
    return back(data?.length ? "unsubscribed" : "invalid");
  }
  const t = u.searchParams.get("t");
  if (unfollow && UUID.test(unfollow) && t && UUID.test(t)) {
    const { data: sub } = await sb.from("subscribers").select("id").eq("manage_token", t).maybeSingle();
    if (!sub) return back("invalid");
    await sb.from("follows").delete().eq("id", unfollow).eq("subscriber_id", sub.id);
    return back("unfollowed");
  }
  return back("invalid");
});
