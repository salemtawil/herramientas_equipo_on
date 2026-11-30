# NPS por sistema Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Herramienta "NPS por sistema": tabla de NPS por sistema y semana, más una lista de detractores con estado, nota y quién lo atendió, guardados en Supabase.

**Architecture:**
- La lectura es en vivo: el backend Flask consulta en paralelo los 8 endpoints `/projects/<clave>/nps` de `admin-api.compi.sh`.
- El cálculo se hace con funciones puras.
- En Supabase solo se guarda el seguimiento (`nps_followups`).
- El Modo prueba usa un almacén en memoria.

**Tech Stack:** Flask, Jinja, requests, supabase-py y pytest. No se agregan dependencias nuevas.

**Spec:** `docs/superpowers/specs/2026-11-30-nps-sistemas-design.md`

## Global Constraints

- **Escalas:** promotor 9–10, pasivo 7–8, detractor 0–6. NPS = (promotores − detractores) / con puntaje × 100, redondeado a entero.
- **Semanas:** de lunes a domingo, en `America/New_York`. Rangos de 4, 8 o 12 semanas, con 8 por defecto.
- **Id de respuesta:** `id`, o si no `npsId`, o si no `"<phoneNumber>-<createdAt>"`. Si `createdAt` es menor que 10¹² se multiplica por 1000.
- **Complice (`veho`):** no recibe fechas y se filtra localmente.
- **Estados:** `pendiente`, `contactado`, `resuelto`.
- **Textos y estilos:** la interfaz en español, los estilos en `static/styles.css` y las tablas dentro de `table-wrap`.

## Review Focus

1. Si un sistema responde 500 o 401 aunque se reintente, se muestra un aviso en su fila y el resto carga. *(Tarea 1)*
2. Si un `score` viene como texto, vacío o nulo, no cuenta para el NPS y no rompe nada. *(Tarea 1)*
3. Una respuesta del domingo a las 23:30 en Nueva York (que ya es lunes en UTC) se cuenta en la semana del domingo. *(Tarea 1)*
4. Si Supabase no está configurado, la página muestra el NPS con un aviso y el guardado indica el error. *(Tarea 3)*
5. Un POST con un sistema o estado inválido no se guarda. *(Tarea 3)*

---

### Task 1: Cliente y cálculo

**Files:**
- Create: `utils/multiadmin_nps.py`
- Create: `utils/nps_calculo.py`
- Test: `tests/test_nps_sistemas.py`

**Interfaces — Produces:**

| Función | Qué devuelve |
|---|---|
| `multiadmin_nps.SISTEMAS` | lista de `(clave, nombre)` en el orden de la spec |
| `multiadmin_nps.normalizar(item) -> dict` | `{id, telefono, nombre, puntaje: float\|None, comentario, creado_ms}` |
| `multiadmin_nps.listar_nps(clave, desde_ms, hasta_ms, sesion=None) -> list[dict]` | las respuestas normalizadas |
| `multiadmin_nps.listar_todos(desde_ms, hasta_ms) -> dict[clave, {"respuestas": list, "error": str}]` | lo de cada sistema, con su error si falla |
| `nps_calculo.categoria(puntaje)` | `"promotor"`, `"pasivo"`, `"detractor"` o `None` |
| `nps_calculo.resumen(respuestas) -> dict` | `{respuestas, con_puntaje, promotores, pasivos, detractores, nps: int\|None}` |
| `nps_calculo.semanas(n, ahora) -> list[date]` | los lunes, del más antiguo al más reciente |
| `nps_calculo.lunes_de(creado_ms) -> date` | el lunes de la semana de esa respuesta |
| `nps_calculo.tabla(por_sistema, lunes) -> dict` | `{filas: [{clave, nombre, error, celdas: [resumen], rango: resumen}], total: {celdas, rango}}` |

- [ ] Pruebas:
  - `categoria` en 6, 7, 8 y 9.
  - `resumen` con un puntaje `None`.
  - `normalizar` con fechas en segundos y en milisegundos, y con el id de respaldo.
  - `listar_nps("veho")` sin parámetros y con filtro local.
  - Respuestas envueltas en `Items`.
  - Reintento ante 401.
  - `listar_todos` con un sistema que falla.
  - Corte de semana del domingo a las 23:30 en Nueva York.
- [ ] Implementar, reutilizando `_base_url`, `_headers` y `_token` de `utils/multiadmin_llamadas.py`. `listar_todos` usa `ThreadPoolExecutor(max_workers=8)` y un timeout de 20 s por sistema.
- [ ] Correr `pytest tests/test_nps_sistemas.py -q` y verificar que pasa.

### Task 2: Almacén de seguimiento

**Files:**
- Create: `utils/nps_seguimiento_store.py`
- Create: `supabase_nps_followups.sql`
- Test: `tests/test_nps_sistemas.py`

**Interfaces — Produces:**
- `SupabaseNpsStore.from_env()`
- `MemoriaNpsStore()`
- Ambos con `seguimientos(claves: list[tuple]) -> dict[(sistema, id), fila]` y `guardar(sistema, respuesta_id, datos) -> fila`, que hace upsert y siempre actualiza `updated_at`.
- `NpsConfigError` y `NpsError`.
- `obtener_store()`

- [ ] Pruebas del almacén en memoria: guardar, leer y sobrescribir.
- [ ] Implementar siguiendo el patrón de `incidencias_chats_store.py`. El SQL usa clave primaria (`sistema`, `respuesta_id`), un check sobre `estado` y RLS activado sin políticas.

### Task 3: Blueprint, plantilla y navegación

**Files:**
- Create: `tools/nps_sistemas.py` (blueprint `nps_sistemas`, rutas `GET /nps-sistemas/` y `POST /nps-sistemas/seguimiento`)
- Create: `templates/nps_sistemas.html`
- Modify: `app.py`, `utils/navegacion.py` (grupo Datos), `static/styles.css`, `README.md`
- Test: `tests/test_nps_sistemas.py`

**Parámetros de la ruta GET:** `semanas` (4, 8 o 12), `sistema`, `semana` (lunes en ISO), `estado` (`pendiente` por defecto, `todos` o uno de los estados) y `prueba=1`.

**El POST:**
- Valida el sistema contra `SISTEMAS` y el estado contra la lista de estados.
- Recorta la nota a 500 caracteres y "atendido por" a 80.
- Guarda una copia del nombre, teléfono, puntaje, comentario y fecha de respuesta, que llegan en campos ocultos.
- Redirige a la vista con los mismos filtros.
- Si `prueba=1`, usa un `MemoriaNpsStore` del módulo.

**Pasos:**
- [ ] Pruebas de ruta con `listar_todos` y el almacén simulados:
  - El GET muestra el NPS y los detractores pendientes.
  - Un sistema con error muestra su aviso.
  - El POST guarda y redirige.
  - Un estado inválido no se guarda.
  - Sin Supabase aparece el aviso.
  - En Modo prueba no toca Supabase.
- [ ] Implementar y correr toda la suite: `pytest -q`.

### Task 4: Verificación manual

- [ ] Abrir `/nps-sistemas/` con `.env` en Modo prueba.
- [ ] Comparar el NPS de Compinche en los últimos 30 días contra el multiadmin.
- [ ] Revisar en escritorio y en ventana angosta.
