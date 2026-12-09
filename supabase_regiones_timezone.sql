-- Usuarios a Sheets: regiones de Amazon Flex aprendidas y su zona horaria.
-- Ejecutar una vez en el editor SQL de Supabase.
-- RLS activado sin políticas: solo el backend (service role) puede leer y escribir.
-- La lista fija del código (REGION_TIMEZONE_MAP) sigue siendo la base; aquí solo
-- se guardan las regiones que no estaban en ella, resueltas con IA o a mano.

create table if not exists public.regiones_timezone (
  region text primary key,             -- nombre normalizado (minúsculas, sin acentos)
  region_original text not null default '',
  tz text not null
    check (tz in ('ET', 'CT', 'MT', 'AZ', 'PT', 'AKT', 'HT', 'desconocida')),
  origen text not null default 'ia'
    check (origen in ('ia', 'manual')),
  revisada boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists regiones_timezone_revisada_idx
  on public.regiones_timezone (revisada, updated_at desc);

alter table public.regiones_timezone enable row level security;
