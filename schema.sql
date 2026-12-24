-- Fare watch (round trips): run in the Supabase SQL editor (SQL Editor -> New query -> Run).
-- Safe to run again: it creates what is missing and replaces the functions.

-- One-time upgrade: the first version stored one-way fares (no return_date). That data
-- cannot be compared with round-trip prices, so those old tables are removed. This block
-- only fires while the old one-way layout is present, so re-running never wipes history.
do $$
begin
  if exists (select 1 from information_schema.tables
             where table_schema = 'public' and table_name = 'fare_latest')
     and not exists (select 1 from information_schema.columns
             where table_schema = 'public' and table_name = 'fare_latest' and column_name = 'return_date')
  then
    drop table if exists public.fare_latest, public.fare_daily, public.fare_deals, public.fare_runs cascade;
  end if;
end $$;

-- One-time reset from an earlier version of this bot (it used another fare source and
-- 18-20 day trips, which would create fake drops against today's prices).
-- Fires only while fare_checks (new in this version) does not exist yet.
do $$
begin
  if not exists (select 1 from information_schema.tables
                 where table_schema = 'public' and table_name = 'fare_checks')
     and exists (select 1 from information_schema.tables
                 where table_schema = 'public' and table_name = 'fare_latest')
  then
    truncate public.fare_latest, public.fare_daily, public.fare_deals, public.fare_runs;
  end if;
end $$;

-- Latest known fare for each trip: departure date, return date, airport and airline.
-- price = round trip, business class, total for all travellers (2 adults), INR.
create table if not exists public.fare_latest (
  depart_date     date        not null,
  return_date     date        not null,
  dest            text        not null check (dest in ('JFK', 'EWR')),
  airline         text        not null,
  price           integer     not null,
  prev_price      integer,
  flights         text,                -- outbound flight numbers
  stops           smallint,            -- outbound stops
  duration_min    integer,             -- outbound minutes
  ret_flights     text,                -- return flight numbers
  ret_stops       smallint,
  ret_duration_min integer,
  link            text,                -- Google Flights results for this exact trip
  is_deal         boolean     not null default false,  -- a deal right now (as of the last check)
  last_deal_price integer,             -- price when this trip was last recorded as a deal
  first_seen      timestamptz not null default now(),
  last_seen       timestamptz not null default now(),
  primary key (depart_date, return_date, dest, airline)
);

-- Price history: one row per trip per day (lowest and last price seen that day).
-- The median used for deal detection is calculated from low_price.
create table if not exists public.fare_daily (
  depart_date date    not null,
  return_date date    not null,
  dest        text    not null check (dest in ('JFK', 'EWR')),
  airline     text    not null,
  seen_on     date    not null,
  low_price   integer not null,
  last_price  integer not null,
  checks      integer not null default 1,
  primary key (depart_date, return_date, dest, airline, seen_on)
);
create index if not exists fare_daily_seen_on on public.fare_daily (seen_on);

-- Every new deal the bot found. "notified" is for the Telegram step later.
create table if not exists public.fare_deals (
  id           bigint generated always as identity primary key,
  created_at   timestamptz not null default now(),
  depart_date  date,
  return_date  date,
  dest         text,
  airline      text,
  level        text,
  price        integer,
  prev_price   integer,
  typical      integer,
  savings      integer,
  reasons      text,
  flights      text,
  ret_flights  text,
  link         text,
  notified     boolean not null default false
);

-- One row per run, so you can see the bot is alive.
create table if not exists public.fare_runs (
  id              bigint generated always as identity primary key,
  ran_at          timestamptz not null default now(),
  seconds         integer,
  searches        integer,
  searches_failed integer,
  fares_found     integer,
  deals           integer,
  new_deals       integer,
  note            text
);

-- Columns added after the first round-trip release (safe on new and existing tables).
alter table public.fare_latest add column if not exists is_deal boolean not null default false;
alter table public.fare_latest add column if not exists ret_flights text;
alter table public.fare_latest add column if not exists ret_stops smallint;
alter table public.fare_latest add column if not exists ret_duration_min integer;
alter table public.fare_deals  add column if not exists ret_flights text;
alter table public.fare_runs   add column if not exists source text;       -- fare source of that run
alter table public.fare_runs   add column if not exists api_calls integer; -- paid calls in that run

-- When each (departure, return) pair was last searched, so each run checks the oldest ones.
create table if not exists public.fare_checks (
  depart_date date        not null,
  return_date date        not null,
  checked_at  timestamptz not null default now(),
  fares_found integer,
  primary key (depart_date, return_date)
);

-- Tables: only the bot's server key (service_role) may read or write them directly.
alter table public.fare_latest enable row level security;
alter table public.fare_daily  enable row level security;
alter table public.fare_deals  enable row level security;
alter table public.fare_runs   enable row level security;
alter table public.fare_checks enable row level security;
revoke all on public.fare_latest, public.fare_daily, public.fare_deals, public.fare_runs, public.fare_checks
  from public, anon, authenticated;
grant select, insert, update, delete
  on public.fare_latest, public.fare_daily, public.fare_deals, public.fare_runs, public.fare_checks to service_role;


-- ============ Bot functions (service_role only) ============

-- Previous price and medians for every fare, in one call.
create or replace function public.fare_context(window_days integer default 14)
returns jsonb
language sql stable
set search_path = public
as $$
  with since as (
    select ((now() at time zone 'Asia/Kolkata')::date - window_days) as d
  )
  select jsonb_build_object(
    'latest', coalesce((
      select jsonb_agg(jsonb_build_object(
        'depart_date', l.depart_date, 'return_date', l.return_date, 'dest', l.dest, 'airline', l.airline,
        'price', l.price, 'last_seen', l.last_seen, 'last_deal_price', l.last_deal_price))
      from fare_latest l
      where l.depart_date >= (now() at time zone 'Asia/Kolkata')::date), '[]'::jsonb),
    'exact', coalesce((
      select jsonb_agg(jsonb_build_object(
        'depart_date', x.depart_date, 'return_date', x.return_date, 'dest', x.dest, 'airline', x.airline,
        'median', x.median, 'samples', x.samples))
      from (
        select depart_date, return_date, dest, airline,
               percentile_cont(0.5) within group (order by low_price) as median,
               count(*) as samples
        from fare_daily, since
        where seen_on >= since.d
          and depart_date >= (now() at time zone 'Asia/Kolkata')::date
        group by depart_date, return_date, dest, airline
      ) x), '[]'::jsonb),
    'checks', coalesce((
      select jsonb_agg(jsonb_build_object(
        'depart_date', c.depart_date, 'return_date', c.return_date, 'checked_at', c.checked_at))
      from fare_checks c
      where c.depart_date >= (now() at time zone 'Asia/Kolkata')::date), '[]'::jsonb),
    -- 'unknown' when prices exist but no run recorded its source (older versions of the bot),
    -- so the bot treats them as another source and clears them once.
    'last_source', coalesce(
      (select r.source from fare_runs r where r.source is not null order by r.ran_at desc limit 1),
      case when exists (select 1 from fare_latest) then 'unknown' end),
    'calls_today', (select coalesce(sum(r.api_calls), 0) from fare_runs r
                    where (r.ran_at at time zone 'Asia/Kolkata')::date = (now() at time zone 'Asia/Kolkata')::date)
  );
$$;

-- Clears prices, history, deals and date checks (keeps the run log). The bot calls this when
-- the fare source changes, because prices from different sources must not be compared.
create or replace function public.reset_fares()
returns void
language sql
set search_path = public
as $$
  -- "where true": Supabase refuses DELETE without a WHERE clause
  delete from fare_latest where true;
  delete from fare_daily where true;
  delete from fare_checks where true;
  delete from fare_deals where true;
$$;

-- Saves fares: updates fare_latest and adds/updates today's row in fare_daily.
create or replace function public.save_fares(fares jsonb)
returns integer
language plpgsql
set search_path = public
as $$
declare
  today date := (now() at time zone 'Asia/Kolkata')::date;
  n integer;
begin
  insert into fare_latest as t (depart_date, return_date, dest, airline, price, flights, stops,
                                duration_min, ret_flights, ret_stops, ret_duration_min, link,
                                is_deal, last_deal_price, last_seen)
  select f.depart_date, f.return_date, f.dest, f.airline, f.price, f.flights, f.stops,
         f.duration_min, f.ret_flights, f.ret_stops, f.ret_duration_min, f.link,
         coalesce(f.is_deal, false), f.last_deal_price, now()
  from jsonb_to_recordset(fares) as f(depart_date date, return_date date, dest text, airline text,
       price integer, flights text, stops smallint, duration_min integer, ret_flights text,
       ret_stops smallint, ret_duration_min integer, link text, is_deal boolean, last_deal_price integer)
  on conflict (depart_date, return_date, dest, airline) do update set
    prev_price      = t.price,
    price           = excluded.price,
    flights         = excluded.flights,
    stops           = excluded.stops,
    duration_min    = excluded.duration_min,
    ret_flights     = excluded.ret_flights,
    ret_stops       = excluded.ret_stops,
    ret_duration_min = excluded.ret_duration_min,
    link            = excluded.link,
    is_deal         = excluded.is_deal,
    last_deal_price = excluded.last_deal_price,
    last_seen       = excluded.last_seen;
  get diagnostics n = row_count;

  insert into fare_daily as d (depart_date, return_date, dest, airline, seen_on, low_price, last_price)
  select f.depart_date, f.return_date, f.dest, f.airline, today, f.price, f.price
  from jsonb_to_recordset(fares) as f(depart_date date, return_date date, dest text, airline text, price integer)
  on conflict (depart_date, return_date, dest, airline, seen_on) do update set
    low_price  = least(d.low_price, excluded.low_price),
    last_price = excluded.last_price,
    checks     = d.checks + 1;

  return n;
end;
$$;

-- Records which (departure, return) pairs were just searched.
create or replace function public.mark_checked(checks jsonb)
returns integer
language sql
set search_path = public
as $$
  with up as (
    insert into fare_checks as k (depart_date, return_date, checked_at, fares_found)
    select c.depart_date, c.return_date, now(), c.fares_found
    from jsonb_to_recordset(checks) as c(depart_date date, return_date date, fares_found integer)
    on conflict (depart_date, return_date) do update set
      checked_at = excluded.checked_at, fares_found = excluded.fares_found
    returning 1)
  select count(*)::integer from up;
$$;

revoke execute on function public.fare_context(integer), public.save_fares(jsonb), public.mark_checked(jsonb),
  public.reset_fares() from public, anon, authenticated;
grant execute on function public.fare_context(integer), public.save_fares(jsonb), public.mark_checked(jsonb),
  public.reset_fares() to service_role;


-- ============ Dashboard functions (read-only, callable with the publishable key) ============
-- They return fare data only (public prices). Nothing here can change the database.

create or replace function public.dashboard_data()
returns jsonb
language sql stable
security definer
set search_path = public
as $$
  with today as (select (now() at time zone 'Asia/Kolkata')::date as d),
  med as (
    select depart_date, return_date, dest, airline,
           percentile_cont(0.5) within group (order by low_price) as median,
           count(*) as samples
    from fare_daily, today
    where seen_on >= today.d - 14 and depart_date >= today.d
    group by depart_date, return_date, dest, airline
  )
  select jsonb_build_object(
    'generated_at', now(),
    'today', (select d from today),
    'fares', coalesce((
      select jsonb_agg(jsonb_build_object(
        'date', l.depart_date, 'ret', l.return_date, 'dest', l.dest, 'airline', l.airline,
        'price', l.price, 'prev', l.prev_price, 'flights', l.flights, 'stops', l.stops,
        'mins', l.duration_min, 'ret_flights', l.ret_flights, 'ret_stops', l.ret_stops,
        'ret_mins', l.ret_duration_min, 'link', l.link, 'last_seen', l.last_seen,
        'median', round(m.median), 'samples', m.samples, 'deal', l.is_deal)
        order by l.depart_date, l.price)
      from fare_latest l
      left join med m using (depart_date, return_date, dest, airline)
      cross join today
      where l.depart_date >= today.d), '[]'::jsonb),
    'trend', coalesce((
      select jsonb_agg(jsonb_build_object(
        'day', t.seen_on, 'dest', t.dest, 'month', t.month, 'gap', t.gap, 'low', t.low)
        order by t.seen_on)
      from (
        select seen_on, dest, to_char(depart_date, 'YYYY-MM') as month,
               (return_date - depart_date) as gap, min(low_price) as low
        from fare_daily, today
        where seen_on >= today.d - 90
        group by seen_on, dest, to_char(depart_date, 'YYYY-MM'), (return_date - depart_date)
      ) t), '[]'::jsonb),
    'deals', coalesce((
      select jsonb_agg(to_jsonb(x) - 'notified' order by x.created_at desc)
      from (select * from fare_deals order by created_at desc limit 200) x), '[]'::jsonb),
    'runs', coalesce((
      select jsonb_agg(to_jsonb(r) order by r.ran_at desc)
      from (select * from fare_runs order by ran_at desc limit 336) r), '[]'::jsonb),
    'stats', jsonb_build_object(
      'tracking_since', (select min(seen_on) from fare_daily),
      'history_rows', (select count(*) from fare_daily),
      'deals_total', (select count(*) from fare_deals),
      'runs_total', (select count(*) from fare_runs))
  );
$$;

-- Daily price history of every trip that departs on one date.
create or replace function public.fare_trend(p_date date)
returns jsonb
language sql stable
security definer
set search_path = public
as $$
  select coalesce(jsonb_agg(jsonb_build_object(
           'day', seen_on, 'ret', return_date, 'dest', dest, 'airline', airline,
           'low', low_price, 'last', last_price) order by seen_on), '[]'::jsonb)
  from fare_daily
  where depart_date = p_date;
$$;

revoke execute on function public.dashboard_data(), public.fare_trend(date) from public;
grant execute on function public.dashboard_data(), public.fare_trend(date)
  to anon, authenticated, service_role;
