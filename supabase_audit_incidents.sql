-- Incidencias del sistema para las auditorías (diciembre 2026).
-- La IA de chats y de CSAT las recibe para las conversaciones de esas fechas (día local del equipo).
create table if not exists public.audit_system_incidents (
  id uuid primary key default gen_random_uuid(),
  fecha_inicio date not null,
  fecha_fin date not null,
  hora_inicio time,
  hora_fin time,
  sistema text not null,
  descripcion text not null,
  creado_en timestamptz not null default now(),
  constraint audit_system_incidents_fechas_check check (fecha_fin >= fecha_inicio)
);
alter table public.audit_system_incidents enable row level security;
create index if not exists audit_system_incidents_fecha_fin_idx on public.audit_system_incidents (fecha_fin);
