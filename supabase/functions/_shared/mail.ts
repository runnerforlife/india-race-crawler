// Email through Gmail (GMAIL_USER + GMAIL_APP_PASSWORD, no domain needed, 500 a day) or Resend (RESEND_API_KEY,
// once the site has a domain), in the site's look: white, black type, one orange accent.
import { createClient } from "npm:@supabase/supabase-js@2.45.4";
import { SMTPClient } from "https://deno.land/x/denomailer@1.6.0/mod.ts";
import type { OpenRace } from "./races.ts";

export const FN_URL = `${Deno.env.get("SUPABASE_URL")}/functions/v1`;
const GMAIL_USER = Deno.env.get("GMAIL_USER");
const FROM = Deno.env.get("MAIL_FROM") ?? (GMAIL_USER ? `mynextrun <${GMAIL_USER}>` : "mynextrun <onboarding@resend.dev>");

export const db = () =>
  createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!, { auth: { persistSession: false } });

// The site's address lives in app_config (key site_url), so renaming the Vercel project or adding a domain
// is one SQL update, with no redeploy. The SITE_URL secret overrides it.
const { data: siteRow } = await db().from("app_config").select("value").eq("key", "site_url").maybeSingle();
export const SITE_URL = (Deno.env.get("SITE_URL") ?? siteRow?.value ?? "https://mynextrun.vercel.app").replace(/\/$/, "");

export const esc = (v: unknown) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
const safeUrl = (u?: string | null) => (/^https?:\/\//i.test(u || "") ? u! : SITE_URL);

const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const fmt = (iso: string) => { const [, m, d] = iso.split("-").map(Number); return `${d} ${MON[m - 1]}`; };
const km = (d: number) => d >= 42 && d <= 42.3 ? "Marathon" : d >= 21 && d <= 21.2 ? "Half" : d >= 160 && d <= 162 ? "100 mi" : `${+(+d).toFixed(1)}K`;

export function unsubscribeUrl(manageToken: string) {
  return `${FN_URL}/manage?unsubscribe=${manageToken}`;
}

export async function send(to: string, subject: string, html: string, text: string, manageToken?: string) {
  const headers: Record<string, string> = {};
  if (manageToken) {
    headers["List-Unsubscribe"] = `<${unsubscribeUrl(manageToken)}>`;
    headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click";
  }
  const key = Deno.env.get("RESEND_API_KEY");
  if (!key) {
    const pass = Deno.env.get("GMAIL_APP_PASSWORD");
    if (!GMAIL_USER || !pass) throw new Error("No mail sender: set GMAIL_USER and GMAIL_APP_PASSWORD, or RESEND_API_KEY");
    const client = new SMTPClient({ connection: { hostname: "smtp.gmail.com", port: 465, tls: true, auth: { username: GMAIL_USER, password: pass.replace(/\s/g, "") } } });
    try {
      await client.send({ from: FROM, to, subject, content: text, html, headers });
    } finally {
      await client.close();
    }
    return;
  }
  const res = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: JSON.stringify({ from: FROM, to: [to], subject, html, text, headers }),
  });
  if (!res.ok) throw new Error(`Resend ${res.status}: ${(await res.text()).slice(0, 300)}`);
}

export function layout(title: string, body: string, footer: string) {
  return `<!doctype html><html><body style="margin:0;background:#f4f4f5;font-family:Barlow,Helvetica,Arial,sans-serif;color:#0d0d0f">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:24px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#fff;border-radius:12px;overflow:hidden">
<tr><td style="background:#0d0d0f;color:#f3f3f4;padding:18px 24px;font:800 22px/1 'Barlow Condensed',Helvetica,Arial,sans-serif">mynextrun<span style="color:#ff5a1f">.</span></td></tr>
<tr><td style="padding:24px"><h1 style="margin:0 0 14px;font:800 26px/1.1 'Barlow Condensed',Helvetica,Arial,sans-serif">${esc(title)}</h1>${body}</td></tr>
<tr><td style="padding:16px 24px 22px;border-top:1px solid #e7e7ea;font-size:13px;line-height:1.5;color:#6b6c72">${footer}</td></tr>
</table></td></tr></table></body></html>`;
}

export function button(href: string, label: string) {
  return `<a href="${esc(href)}" style="display:inline-block;background:#0d0d0f;color:#fff;text-decoration:none;font-weight:600;padding:12px 20px;border-radius:999px">${esc(label)}</a>`;
}

export function raceRow(e: OpenRace, note?: string) {
  const place = [e.city, e.state].filter(Boolean).join(", ") || "Location to be announced";
  const dists = (e.distancesKm || []).map(km).join(" · ");
  const closing = e.estimated ? "Closing date not published" : e.left === 0 ? "Entries close today" : `Entries close ${fmt(e.close)}`;
  return `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-top:1px solid #e7e7ea"><tr><td style="padding:14px 0">
<div style="font-size:13px;color:#6b6c72">${esc(fmt(e.start))} · ${e.terrain === "trail" ? "Trail" : "Road"}</div>
<div style="font:800 20px/1.15 'Barlow Condensed',Helvetica,Arial,sans-serif;margin:2px 0">${esc(e.name)}</div>
<div style="font-size:14px">${esc(place)}${dists ? ` · ${esc(dists)}` : ""}</div>
<div style="font-size:14px;margin-top:6px;${note ? "color:#ff5a1f;font-weight:600" : "color:#6b6c72"}">${esc(note || closing)}</div>
<div style="margin-top:8px;font-size:14px"><a href="${esc(safeUrl(e.regUrl || e.url))}" style="color:#0d0d0f;font-weight:600">${e.regUrl && e.regUrl !== e.url ? "Register" : "Race website"} ↗</a></div>
</td></tr></table>`;
}

export const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
  "Access-Control-Allow-Headers": "content-type",
};
export const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { ...cors, "Content-Type": "application/json" } });
