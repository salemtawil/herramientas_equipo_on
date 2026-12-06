# Turnos de trabajo con agentes de Chatwoot — diseño

Fecha: 2026-12-05 · Herramienta: `turnos_trabajo`

## Intención

Configurar los turnos hoy es incómodo y los datos están sucios: 129 agentes, de
los cuales 82 están en "Sin turno" y 79 de ellos son duplicados que crea cada
subida del CSV de reporte (`registrar_agentes_desde_dataframe`). Además, los
reportes resuelven el turno por nombre con respaldo por primer nombre, lo que
asigna mal a personas como Diego Cova o Simon Cova.

Queremos que la lista de agentes venga de Chatwoot (la fuente real), que cada
agente se identifique por su ID de Chatwoot y que asignar turnos sea una sola
tabla clara con un selector por agente.

## Objetivos

- La lista de agentes se toma de Chatwoot (`ChatwootClient().listar_agentes()`,
  ya existente) con un botón "Sincronizar con Chatwoot".
- Cada agente se guarda con su ID de Chatwoot como clave estable.
- Limpieza única: migrar las asignaciones actuales por email y descartar los
  duplicados `report:*`.
- Pantalla nueva y simple: tabla de agentes, selector de turno por fila,
  filtros y un solo botón "Guardar cambios".
- Los reportes dejan de crear agentes y dejan de asignar turnos equivocados
  por coincidencia de primer nombre.

## No objetivos

- No se escribe nada en Chatwoot (no se tocan Teams ni agentes allí). Opción A
  elegida por el usuario.
- No se crean tablas nuevas en Supabase: se sigue usando la fila
  `work_shift_state` / `id='main'` (enfoque 1 elegido).
- No se resuelve la escritura concurrente de dos admins (riesgo bajo, aceptado).
- No se cambian horarios de turnos ni metas de ranking.

## Anti-objetivos (fallaría aunque funcione)

- Romper cualquier reporte que usa turnos: `reporte_agentes`,
  `auditoria_salientes`, `comparar_csv`, `usuarios_a_sheets`, `auditoria_chats`,
  `chatwoot_reportes`.
- Perder las asignaciones actuales que sí son correctas.
- Permitir renombrar turnos desde la UI: los nombres "Madrugada",
  "Media noche", "Tarde/Noche" están atados a horarios en
  `utils/chatwoot_reportes.py` (líneas ~39-41, 259, 335) y a metas en
  `utils/config_ranking.py`.

## Restricciones

- Flask server-rendered, sin SPA (AGENTS.md). Estilos en `static/styles.css`,
  tabla dentro de `table-wrap`, textos en español.
- El `.env` local apunta a Supabase de producción: probar con el almacenamiento
  local / modo prueba (los tests ya aíslan el store en `tests/conftest.py`).
- Credenciales de Chatwoot solo del lado servidor (ya es así).
- `obtener_turnos_configurados()` debe seguir devolviendo
  `{nombre_turno: [nombres]}`: lo consumen `utils/turnos.py` y
  `utils/auditoria_chats_motor.resolver_agentes`, que cruza por el `name` de
  Chatwoot normalizado.

## Enfoques considerados

1. **Rehacer el store JSON actual con ID de Chatwoot como clave** — elegido.
   Cambio mínimo, sin migración de esquema, los consumidores no cambian de
   firma. No resuelve escrituras concurrentes.
2. Tablas normalizadas en Supabase (una fila por agente). Resuelve concurrencia
   pero exige migración de esquema y reescribir el store y sus consumidores.
   Descartado por costo/riesgo para la misma mejora visible.
3. Leer Chatwoot en vivo y guardar solo `id → turno`. Hace depender cada página
   y reporte de Chatwoot y pierde agentes que no están allí (p. ej. Jesus
   Maneiro). Descartado.

## Diseño

### Datos (estado `version: 2`, misma fila)

- `shifts`: igual que hoy (`id`, `name`, `order`, `active`). `active=false`
  significa "oculto": no aparece en el selector ni en reportes (ya lo respeta
  `obtener_turnos_configurados`). Se usará para ocultar Oficina si el usuario
  lo decide desde la pantalla.
- `agents`: clave `cw:<chatwoot_id>` para agentes de Chatwoot. Campos:
  `chatwoot_id`, `name` (nombre de Chatwoot), `email`, `role`
  (`agent`/`administrator`), `in_chatwoot` (bool), `active` (cuenta en
  reportes), `source` (`chatwoot` | `manual`), `created_at`, `updated_at`.
  Se mantienen `first_name`/`last_name` derivados de `name` para no romper a
  quien los lea; `nombre_completo()` pasa a preferir `name`.
- `assignments`: igual (`agent_key → shift_id`).
- `history`: se recorta a las 200 entradas más recientes en cada guardado.
- `last_sync_at`: fecha de la última sincronización con Chatwoot.

### Migración única v1 → v2

No es silenciosa: mientras el estado no sea `version: 2`, la página muestra
un aviso "Migrar a Chatwoot" con una **vista previa** (agentes migrados con su
turno, conservados como manuales, descartados) y un botón "Confirmar
migración". Solo al confirmar se guarda. Debe ser idempotente. Mientras no se
confirme, todo sigue funcionando con v1.

1. Antes de guardar, copiar el estado v1 completo en la misma tabla con
   `id='main-backup-v1'` (y en archivo local si no hay Supabase).
2. Traer agentes de Chatwoot. Para cada uno, buscar su registro v1 en este
   orden:
   1. por email (sin mayúsculas), si ese registro tiene turno real;
   2. si no hubo coincidencia por email, o el registro por email está en Sin
      turno: por nombre normalizado exacto (`name` de Chatwoot vs
      `nombre_completo` v1) entre registros v1 con turno real, de cualquier
      origen (`agents_csv`, `legacy:`, `report:`);
   3. si nada coincide: Sin turno. `active` se toma del registro elegido; si
      no hay, `true`.
   Todo registro v1 usado en este paso cuenta como "con par en Chatwoot".
3. Registros v1 sin par en Chatwoot y con turno real (en producción hoy: Jesus
   Maneiro) se conservan como `source: manual`, `in_chatwoot: false`.
4. Todos los registros `report:*` y los que queden en Sin turno sin par en
   Chatwoot se descartan.
5. Registrar en historial un resumen: migrados, conservados manuales,
   descartados.
6. Si Chatwoot falla, no migrar (mostrar aviso) y seguir con v1.

### Sincronización con Chatwoot

Botón "Sincronizar con Chatwoot" (POST). Agrega agentes nuevos en Sin turno
(marcados como nuevos para el filtro), actualiza nombre/email/rol, y marca
`in_chatwoot=false` a los que ya no aparecen (conservan su turno; se muestran
con aviso y botón "Quitar"). No se sincroniza automáticamente en cada carga.

### Pantalla

```
Turnos de trabajo                    [Sincronizar con Chatwoot]
Última sincronización: hoy 09:12 · 53 agentes · Almacenamiento: Compartido

[Madrugada 12] [Media noche 6] [Tarde/Noche 13] [Admin 12] ... [Sin turno 9]
Buscar: [________]   Filtro: (Todos) (Sin turno) (Nuevos) (Fuera de Chatwoot)

┌ Agente ─────────────────┬ Rol ───┬ Turno ─────────┬ Reportes ┐
│ Diego Cova              │ agent  │ [Sin turno ▾]  │ [✓]      │
│ diego.c@…               │        │                │          │
│ Maria Rivas             │ agent  │ [Madrugada ▾]  │ [✓]      │
└─────────────────────────┴────────┴────────────────┴──────────┘
                     3 cambios sin guardar   [Guardar cambios]

▸ Turnos (mostrar/ocultar)     ▸ Acciones avanzadas     ▸ Historial
```

- Una sola tabla en `table-wrap`; las tarjetas de turno arriba sirven como
  conteo y como filtro rápido.
- Los selectores se guardan juntos con "Guardar cambios" (reusa la ruta
  `mover-masivo`); un contador JS muestra cambios pendientes y las filas
  cambiadas se resaltan.
- Columna "Reportes": casilla que corresponde a `active` (reemplaza
  Desactivar/Reactivar). Se guarda con el mismo botón.
- Sección "Turnos": lista de turnos con interruptor mostrar/ocultar. Sin
  renombrar ni crear (fuera de alcance).
- "Acciones avanzadas": se mantiene "Mover todos a Sin turno" (confirmación SI).
- Se eliminan: importar `agents.csv` y "Vaciar lista de agentes" (Chatwoot los
  reemplaza). Se eliminan sus rutas y funciones.

### Reportes

- `tools/reporte_agentes.construir_contexto_reporte` deja de llamar a
  `registrar_agentes_desde_dataframe` (se elimina la función).
- `obtener_turnos_configurados()` mantiene firma y salida; los nombres son el
  `name` de Chatwoot (y el nombre para los manuales).
- `utils/turnos.obtener_turno`: si el nombre coincide exacto con un agente
  conocido que está en Sin turno (o en un turno oculto), devuelve
  "Sin asignar" en lugar de usar el respaldo por primer nombre. Cómo exponer
  esa lista de nombres conocidos sin cambiar la salida de
  `obtener_turnos_configurados` queda al constructor (p. ej. una función
  aparte en el store que `obtener_turno` consulte cuando se le pasa config).

### Nombres de CSV de reporte vs Chatwoot (verificado 2026-12-05)

Los 38 nombres distintos subidos en CSV de reporte durante la última semana
coinciden exacto (normalizado) con el `name` de Chatwoot. Los 31 que no
coinciden son de subidas antiguas (nombres cortos o personas que ya no están).
Por eso basta con el `name` de Chatwoot; no hace falta campo de alias.

## Decisiones tomadas por mí (corregibles)

- Migración con vista previa y confirmación, no automática.
- Orden de coincidencia en migración: email, luego nombre exacto entre
  registros con turno real.

- Admins de Chatwoot (16) aparecen en la lista igual que los agentes; el rol se
  muestra para poder filtrarlos visualmente.
- Sincronización manual, no automática.
- Se elimina la importación por CSV y "Vaciar lista".
- Historial recortado a 200 entradas.
- Oficina no se oculta automáticamente: lo decide el usuario en la pantalla.

## Queda al constructor

- Dónde vive exactamente la migración y su disparo, siempre idempotente y con
  respaldo previo.
- Estructura interna de JS/CSS siguiendo los estilos existentes.
- Tests: migración (email, nombre, manual, descartes, respaldo), sincronización
  (nuevos, salidos), `obtener_turno` sin respaldo erróneo, rutas principales.
