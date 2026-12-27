
-- Isolated OSHA Outreach retail orders. No classroom, schedule, inventory or certificate records are touched.
create table public.osha_outreach_catalog (
 variant_key text primary key check (variant_key ~ '^(10|30):(construction|general-industry):(en|es)$'),
 hsi_sku text unique not null check (hsi_sku ~ '^EC-OSHA(10|30)(CON|GEN)(SP)?$'),
 unit_cents integer not null check (unit_cents between 1 and 100000),
 enabled boolean not null default false
);
create table public.osha_outreach_orders (
 id uuid primary key default gen_random_uuid(),
 request_key uuid unique not null,
 public_receipt uuid unique not null default gen_random_uuid(),
 payer_email text not null check (length(payer_email) between 3 and 254),
 students jsonb not null check (jsonb_typeof(students)='array' and jsonb_array_length(students) between 1 and 12),
 amount integer not null check (amount>0),
 live boolean not null,
 stripe_session text unique,
 stripe_payment_intent text unique,
 stripe_event text unique,
 created_at timestamptz not null default now(),
 paid_at timestamptz
);
create table public.osha_outreach_fulfillment (
 order_id uuid not null references public.osha_outreach_orders(id),
 position integer not null check (position between 1 and 12),
 first_name text not null,last_name text not null,student_email text not null,
 variant_key text not null,hsi_sku text not null,
 live boolean not null,
 queued_at timestamptz not null default now(),
 purchased_at timestamptz, delivered_at timestamptz,
 primary key(order_id,position),
 check(delivered_at is null or (purchased_at is not null and delivered_at>=purchased_at))
);
alter table public.osha_outreach_catalog enable row level security;
alter table public.osha_outreach_orders enable row level security;
alter table public.osha_outreach_fulfillment enable row level security;
revoke all on public.osha_outreach_catalog,public.osha_outreach_orders,public.osha_outreach_fulfillment from public,anon,authenticated;
grant select,insert,update on public.osha_outreach_catalog,public.osha_outreach_orders,public.osha_outreach_fulfillment to service_role;

create function public.osha_outreach_prepare(p_key uuid,p_email text,p_students jsonb,p_live boolean,p_expected integer)
returns public.osha_outreach_orders language plpgsql set search_path='' as $$
declare o public.osha_outreach_orders; snapshot jsonb; total integer; input jsonb;
begin
 if jsonb_typeof(p_students)<>'array' or jsonb_array_length(p_students) not between 1 and 12 then raise exception 'invalid_order'; end if;
 perform pg_advisory_xact_lock(hashtextextended('osha-outreach:'||p_key::text,0));
 select * into o from public.osha_outreach_orders where request_key=p_key;
 if found then
  select jsonb_agg(item-'hsi_sku'-'unit_cents' order by ord) into input from jsonb_array_elements(o.students) with ordinality j(item,ord);
  if o.payer_email<>p_email or input<>p_students or o.live<>p_live or o.amount is distinct from p_expected then raise exception 'idempotency_conflict'; end if;
  return o;
 end if;
 perform 1 from public.osha_outreach_catalog where enabled for share;
 select jsonb_agg(item||jsonb_build_object('hsi_sku',c.hsi_sku,'unit_cents',c.unit_cents) order by ord),sum(c.unit_cents)::integer
 into snapshot,total from jsonb_array_elements(p_students) with ordinality j(item,ord)
 join public.osha_outreach_catalog c on c.variant_key=item->>'variant' and c.enabled;
 if snapshot is null or jsonb_array_length(snapshot)<>jsonb_array_length(p_students) then raise exception 'catalog_unavailable'; end if;
 if total is distinct from p_expected then raise exception 'price_changed'; end if;
 insert into public.osha_outreach_orders(request_key,payer_email,students,amount,live)
 values(p_key,p_email,snapshot,total,p_live) returning * into o;
 return o;
end $$;

create function public.osha_outreach_bind(p_order uuid,p_session text,p_live boolean)
returns void language plpgsql set search_path='' as $$
begin
 update public.osha_outreach_orders set stripe_session=p_session where id=p_order and live=p_live
   and (stripe_session is null or stripe_session=p_session);
 if not found then raise exception 'session_conflict'; end if;
end $$;

create function public.osha_outreach_settle(p_order uuid,p_session text,p_payment text,p_event text,p_amount integer,p_live boolean)
returns boolean language plpgsql set search_path='' as $$
declare o public.osha_outreach_orders;
begin
 select * into o from public.osha_outreach_orders where id=p_order for update;
 if not found or o.stripe_session is distinct from p_session or o.amount is distinct from p_amount or o.live is distinct from p_live then
  raise exception 'payment_mismatch';
 end if;
 if o.paid_at is not null then
  if o.stripe_payment_intent is distinct from p_payment then raise exception 'payment_mismatch'; end if;
  return false;
 end if;
 update public.osha_outreach_orders set paid_at=now(),stripe_payment_intent=p_payment,stripe_event=p_event where id=o.id;
 insert into public.osha_outreach_fulfillment(order_id,position,first_name,last_name,student_email,variant_key,hsi_sku,live)
 select o.id, ord::int, item->>'first',item->>'last',item->>'email',item->>'variant',item->>'hsi_sku',o.live
 from jsonb_array_elements(o.students) with ordinality r(item,ord);
 return true;
end $$;
revoke all on function public.osha_outreach_prepare(uuid,text,jsonb,boolean,integer),public.osha_outreach_bind(uuid,text,boolean),public.osha_outreach_settle(uuid,text,text,text,integer,boolean) from public,anon,authenticated;
grant execute on function public.osha_outreach_prepare(uuid,text,jsonb,boolean,integer),public.osha_outreach_bind(uuid,text,boolean),public.osha_outreach_settle(uuid,text,text,text,integer,boolean) to service_role;

-- HSI training-center advertised MSRP; sales remain off until SKU confirmation and signed sandbox proof.
insert into public.osha_outreach_catalog(variant_key,hsi_sku,unit_cents,enabled) values
 ('10:construction:en','EC-OSHA10CON',7000,false),
 ('10:construction:es','EC-OSHA10CONSP',7000,false),
 ('10:general-industry:en','EC-OSHA10GEN',7000,false),
 ('10:general-industry:es','EC-OSHA10GENSP',7000,false),
 ('30:construction:en','EC-OSHA30CON',15000,false),
 ('30:construction:es','EC-OSHA30CONSP',15000,false),
 ('30:general-industry:en','EC-OSHA30GEN',15000,false),
 ('30:general-industry:es','EC-OSHA30GENSP',15000,false);
