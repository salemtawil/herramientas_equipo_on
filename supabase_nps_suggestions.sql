-- NPS por sistema: revisión y escalado de sugerencias de los usuarios.
-- Ejecutar una vez en el editor SQL de Supabase.
-- RLS activado sin políticas: solo el backend (service role) puede leer y escribir.
-- Los comentarios viven en Multiadmin; aquí se guarda la revisión y una copia del comentario.

create table if not exists public.nps_suggestions (
  sistema text not null,          -- clave de API en Multiadmin: compinche, paripe, veho, shipt, ...
  respuesta_id text not null,     -- id estable de la respuesta de NPS
  estado text not null default 'nueva'
    check (estado in ('nueva', 'revisada', 'escalada', 'descartada')),
  escalar_gerencia boolean not null default false,
  escalar_dev boolean not null default false,
  escalado_en timestamptz,        -- primera vez que se escaló
  manual boolean not null default false, -- marcada a mano («Es sugerencia»)
  resumen text not null default '',
  nota text not null default '',
  revisado_por text not null default '',
  nombre text not null default '',
  telefono text not null default '',
  puntaje numeric,
  comentario text not null default '',
  respondido_en timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (sistema, respuesta_id)
);

create index if not exists nps_suggestions_escaladas_idx
  on public.nps_suggestions (escalado_en desc) where estado = 'escalada';

alter table public.nps_suggestions enable row level security;
