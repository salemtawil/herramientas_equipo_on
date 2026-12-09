-- NPS por sistema: seguimiento de detractores (estado, nota y quién lo atendió).
-- Ejecutar una vez en el editor SQL de Supabase.
-- RLS activado sin políticas: solo el backend (service role) puede leer y escribir.
-- Las respuestas de NPS viven en Multiadmin; aquí solo se guarda el seguimiento y una copia
-- del detractor al momento de cambiar su estado.

create table if not exists public.nps_followups (
  sistema text not null,          -- clave de API en Multiadmin: compinche, paripe, veho, shipt, ...
  respuesta_id text not null,     -- id estable de la respuesta (id, npsId o telefono-createdAt)
  estado text not null default 'pendiente'
    check (estado in ('pendiente', 'no_contesto', 'contactado', 'resuelto')),
  nota text not null default '',
  atendido_por text not null default '',
  nombre text not null default '',
  telefono text not null default '',
  puntaje numeric,
  comentario text not null default '',
  respondido_en timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (sistema, respuesta_id)
);

create index if not exists nps_followups_estado_idx on public.nps_followups (estado, updated_at desc);

alter table public.nps_followups enable row level security;

-- Estado «no_contesto» (se llamó y no contestó). Para tablas creadas antes: se puede volver a ejecutar.
alter table public.nps_followups drop constraint if exists nps_followups_estado_check;
alter table public.nps_followups add constraint nps_followups_estado_check
  check (estado in ('pendiente', 'no_contesto', 'contactado', 'resuelto'));
