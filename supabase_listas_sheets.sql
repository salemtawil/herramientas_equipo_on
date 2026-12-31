-- Listas en Sheets: links de Google Sheets del equipo, con responsable y estado.
-- Ejecutar una vez en el editor SQL de Supabase (se puede repetir sin problema).
-- RLS activado sin políticas: solo el backend (service role) puede leer y escribir.

create table if not exists public.listas_sheets (
  id uuid primary key default gen_random_uuid(),
  sheet_id text not null unique,        -- ID del archivo: el mismo Sheet no se guarda dos veces
  url text not null,
  nombre text not null,
  responsable text not null default '',
  nota text not null default '',
  estado text not null default 'pendiente'
    check (estado in ('pendiente', 'en_uso', 'terminada', 'archivada')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists listas_sheets_updated_at_idx
  on public.listas_sheets (updated_at desc);

alter table public.listas_sheets enable row level security;
