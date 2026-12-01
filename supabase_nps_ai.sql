-- NPS por sistema: criterio versionado de la IA e informes ejecutivos guardados.
-- Ejecutar una vez en el editor SQL de Supabase.
-- RLS activado sin políticas: solo el backend (service role) puede leer y escribir.

create table if not exists public.nps_ai_criteria (
  version integer primary key,
  texto text not null,
  activo boolean not null default false,
  creado_por text not null default '',
  created_at timestamptz not null default now()
);

-- Solo una versión activa a la vez.
create unique index if not exists nps_ai_criteria_un_activo_idx
  on public.nps_ai_criteria (activo) where activo;

create table if not exists public.nps_ai_reports (
  id uuid primary key default gen_random_uuid(),
  tipo text not null check (tipo in ('semanal', 'mensual', 'personalizado')),
  periodo_inicio date not null,
  periodo_fin date not null,
  etiqueta text not null default '',
  criterio_version integer, -- null = criterio base del código
  modelo text not null default '',
  datos jsonb not null default '{}'::jsonb,     -- números calculados por la app, tal como se mostraron
  analisis jsonb not null default '{}'::jsonb,  -- respuesta validada de la IA
  creado_por text not null default '',
  created_at timestamptz not null default now()
);

create index if not exists nps_ai_reports_created_idx on public.nps_ai_reports (created_at desc);

-- Si la tabla ya existía (antes del informe personalizado), esto actualiza el check del tipo.
alter table public.nps_ai_reports drop constraint if exists nps_ai_reports_tipo_check;
alter table public.nps_ai_reports
  add constraint nps_ai_reports_tipo_check check (tipo in ('semanal', 'mensual', 'personalizado'));

alter table public.nps_ai_criteria enable row level security;
alter table public.nps_ai_reports enable row level security;
