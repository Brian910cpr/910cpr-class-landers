-- Staging only. Keep this schema off the Supabase exposed schema list.
-- Singleton revision fences every publisher, including a newly created offer
-- absent from a worker's prior per-session dirty list.
create table lw_offer_events.publication (
  singleton boolean primary key default true check (singleton),
  source_revision bigint not null default 0,
  published_revision bigint,
  canonical_revision bigint not null default 0,
  observed_at timestamptz,
  valid_until timestamptz,
  web jsonb,
  calendar text,
  csv text
);
insert into lw_offer_events.publication default values;
revoke all on lw_offer_events.publication from public, anon, authenticated;
grant select, update on lw_offer_events.publication to service_role;

create function lw_offer_events.bump_publication_revision()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
  update lw_offer_events.publication set canonical_revision = source_revision + 1, source_revision = source_revision + 1 where singleton;
  return new;
end;
$$;
revoke all on function lw_offer_events.bump_publication_revision() from public, anon, authenticated;
grant execute on function lw_offer_events.bump_publication_revision() to service_role;

create trigger native_offer_fence_publication
after insert or update of generation on lw_offer_events.availability_dirty
for each row execute function lw_offer_events.bump_publication_revision();

-- The trusted builder reads authoritative offer evidence and the expected
-- revision from one consistent snapshot, renders all formats, then calls
-- this once. This must not be wired to user input. Neither callers with stale
-- revisions nor a slower renderer for the same revision can overwrite a bundle.
create function lw_offer_events.commit_publication(
  p_revision bigint, p_observed_at timestamptz, p_valid_until timestamptz,
  p_web jsonb, p_calendar text, p_csv text
)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare changed bigint;
begin
  if p_revision is null or p_observed_at is null or p_valid_until is null
     or p_observed_at > pg_catalog.clock_timestamp()
     or p_valid_until <= pg_catalog.clock_timestamp()
     or p_valid_until > p_observed_at + interval '15 minutes'
     or pg_catalog.jsonb_typeof(p_web) is distinct from 'object'
     or coalesce(p_calendar, '') = '' or coalesce(p_csv, '') = '' then
    return false;
  end if;
  update lw_offer_events.publication
    set published_revision = p_revision, observed_at = p_observed_at,
        valid_until = p_valid_until, web = p_web, calendar = p_calendar, csv = p_csv
    where singleton and source_revision = p_revision
      and (published_revision is distinct from p_revision or observed_at < p_observed_at)
      and p_valid_until > pg_catalog.clock_timestamp();
  get diagnostics changed = row_count;
  return changed = 1;
end;
$$;
revoke all on function lw_offer_events.commit_publication(bigint,timestamptz,timestamptz,jsonb,text,text)
  from public, anon, authenticated;
grant execute on function lw_offer_events.commit_publication(bigint,timestamptz,timestamptz,jsonb,text,text)
  to service_role;

-- The shared bundle contains checkout offers only, not informational dates.
-- If dirty or expired, an adapter must say "temporarily unverified" (not
-- "no classes") and never serve the stale bookable bundle on any surface.
create view lw_offer_events.fresh_publication with (security_invoker = true) as
select published_revision, observed_at, valid_until, web, calendar, csv
from lw_offer_events.publication
where singleton and published_revision = source_revision
  and valid_until > pg_catalog.clock_timestamp();
revoke all on lw_offer_events.fresh_publication from public, anon, authenticated;
grant select on lw_offer_events.fresh_publication to service_role;
