-- Races sent through the site's "Know a race we're missing?" form, waiting for review.
-- kind 'tip': a runner names a race and its website. kind 'organiser': full details from the organiser.
-- Only the submit function (service role) writes here; RLS with no policies keeps it closed to the public.
create table if not exists public.race_submissions (
  id bigint generated always as identity primary key,
  created_at timestamptz not null default now(),
  kind text not null check (kind in ('tip', 'organiser')),
  name text not null,
  url text not null,
  contact text,
  details jsonb not null default '{}'::jsonb,
  ip_hash text,
  status text not null default 'pending' check (status in ('pending', 'added', 'duplicate', 'rejected')),
  reviewed_at timestamptz,
  review_note text
);
create index if not exists race_submissions_status_idx on public.race_submissions (status, created_at desc);
create index if not exists race_submissions_ip_idx on public.race_submissions (ip_hash, created_at desc);
alter table public.race_submissions enable row level security;
