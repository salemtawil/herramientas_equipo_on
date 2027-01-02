# SLA de agentes Implementation Plan

> **Actualizado:** el máximo pasó de 31 a 185 días (6 meses) y los incumplidos se leen de la descarga CSV por días. Manda el diseño.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Herramienta `/sla-agentes` con el SLA de Chatwoot por agente, filtro por turno y descarga en Excel.

**Architecture:** Métodos nuevos en `ChatwootClient`; lógica pura y Excel en `utils/sla_agentes.py`; blueprint fino en `tools/sla_agentes.py`; template Jinja que reutiliza las clases de `reporte_agentes.html`.

**Tech Stack:** Flask, Jinja, openpyxl (ya en requirements), pytest.

**Spec:** `docs/superpowers/specs/2026-12-30-sla-agentes-design.md`

## Global Constraints
- Sin dependencias, variables de entorno, tablas ni frontend nuevos. Textos de UI en español.
- Período máximo 31 días incluyendo ambos extremos, zona `America/Caracas`.
- Nada del `contact` de Chatwoot llega a la pantalla ni al Excel. Sin aviso sobre la atribución.
- Diffs mínimos en archivos existentes. **No hacer commits.**

## Review Focus
- Chat incumplido sin clave `assignee` → cuenta en «Chats sin agente asignado», no rompe.
- Agente ya borrado de Chatwoot con incumplidos → sale con el nombre que trae `assignee`.
- Período sin chats → KPIs en 0, «—» en el %, y mensaje de que no hay datos; sin división por cero.
- Más de 25 incumplidos → no se pierde ni repite ninguno aunque Chatwoot no ordene la lista.
- Nombre que empieza por `=` → texto en Excel, no fórmula.

### Task 1: Datos y Excel
**Files:** Modify `utils/chatwoot_reportes.py`; Create `utils/sla_agentes.py`; Test `tests/test_sla_agentes.py`

**Interfaces (produces):**
- `ChatwootClient.metricas_sla(rango, agente_id=None) -> dict` (envía `assigned_agent_id` solo si hay agente)
- `ChatwootClient.sla_incumplidos(rango) -> dict` (respuesta cruda con `payload` y `meta`)
- `utils.sla_agentes`: `MAX_DIAS = 31`, `CONSULTAS_EN_PARALELO = 5`, `SIN_AGENTE = "Chats sin agente asignado"`, `TODOS = ""`
- `resolver_rango(periodo, fecha_inicio, fecha_fin) -> RangoChatwoot`; usa `resolver_fechas_periodo` y `construir_rango_chatwoot_fechas`. `ValueError` en español si: falta una fecha en «rango», formato inválido, fin < inicio, inicio futuro o más de 31 días.
- `obtener_sla(rango, turno=TODOS, cliente=None, turnos_config=None) -> dict` con:
  - `filas`: lista de dict `agente, turno, total, incumplidos, cumplimiento, frt, nrt, rt, promedio_frt`; `cumplimiento` es float 0–100 o `None`, `promedio_frt` segundos o `None`. Orden: más incumplidos primero, luego nombre. «Chats sin agente asignado» siempre al final, con turno `""`.
  - `totales`: mismas claves numéricas (sin `promedio_frt`).
  - `incumplidos`: lista de dict `conversacion, url, agente, turno, fecha` (datetime de Caracas), `frt, nrt, rt` (bool).
- `turnos_disponibles(turnos_config=None) -> list[str]`: turnos configurados + `"Sin asignar"`.
- `formatear_duracion(segundos) -> str`: `None`→`"—"`, `45`→`"45 s"`, `100`→`"1 min 40 s"`, `3700`→`"1 h 1 min"`.
- `crear_excel(resultado, rango, turno) -> io.BytesIO`

**Algoritmo de `obtener_sla`:** incumplidos por tramos de tiempo que quepan en 25 filas (sin paginar, ver el diseño) en `ThreadPoolExecutor(5)`; deduplicar. Agentes = `listar_agentes` ∪ asignados de los incumplidos. Con turno elegido se consultan solo los agentes de ese turno (`utils.turnos.obtener_turno`). Métricas por agente en paralelo; el total por agente sale de `metricas_sla`, los incumplidos y sus tipos de la lista. Total sin agente = total de la cuenta − suma de agentes, y nunca menor que sus incumplidos. Un chat cuenta una vez por tipo aunque repita el evento. Cualquier excepción se propaga.

**Excel:** hoja `SLA por agente` (fila 1 período, fila 2 turno, fila 4 cabecera, datos y fila TOTAL; % como fracción con formato `0.0%`; promedio como duración `[h]:mm:ss`) y hoja `Chats incumplidos` (Chat, Agente, Turno, Fecha, 1.ª respuesta, Siguientes respuestas, Resolución con Sí/No, Enlace como hipervínculo). Cabecera en negrita, panel fijo, anchos legibles, texto siempre como string.

- [ ] Tests con un cliente falso (sin red): cifras por agente y tipos; total que cuadra con la cuenta; filtro por turno (sin fila de sin agente); más de 25 incumplidos con respuesta sin orden; cada punto de Review Focus; validaciones de `resolver_rango` (31 días pasa, 32 falla); `formatear_duracion`; Excel releído con openpyxl (hojas, valores, enlace, sin datos del `contact`); parámetros HTTP de los dos métodos del cliente.
- [ ] Verlos fallar, implementar, verlos pasar: `py -3 -m pytest tests/test_sla_agentes.py -q`

### Task 2: Pantalla
**Files:** Create `tools/sla_agentes.py`, `templates/sla_agentes.html`; Modify `app.py`, `utils/navegacion.py`, `static/app.js`, `README.md`; Test `tests/test_sla_agentes_ruta.py`

- `sla_agentes_bp`, endpoint `sla_agentes.index`, `GET/POST /sla-agentes`. GET no consulta Chatwoot. POST `accion=consultar` muestra; `accion=descargar` devuelve `SLA_agentes_<inicio>_<fin>.xlsx`. Campos: `periodo` (hoy|ayer|rango), `fecha_inicio`, `fecha_fin`, `turno`. Turno desconocido → advertencia. Errores: `logger.exception` + `mensaje_error_publico(e, "No se pudo consultar el SLA")` en la misma pantalla, también al descargar.
- `app.py`: registrar el blueprint, añadir `"sla_agentes."` a `ENDPOINTS_CON_AVISO_DE_ALMACENAMIENTO` y subir `app.js` a `"11"`.
- Navegación: grupo Reportes, después de «Reporte de agentes»; título «SLA de agentes», icono `medidor`, descripción «Cumplimiento de SLA de cada agente en Chatwoot por período y turno, con descarga en Excel.» (`inicio.html` y `base.html` leen de ese catálogo).
- Template: contenedor `page-stack reporte-agentes-page` para reutilizar los estilos del período; macros `encabezado`, `mensajes`, `kpis`, `como_funciona`; `table-wrap` + `tabla-ordenable` con `tfoot`. «Sin asignar» se muestra como «Sin turno». Formulario con `data-processing-message`; descarga en un formulario aparte con el período y turno ya consultados en campos ocultos y botón `name="accion" value="descargar"`.
- `static/app.js`, `sortTableByColumn`: si la celda tiene `data-orden`, ordenar por ese valor; si no, igual que hoy. Usarlo en % y promedio.
- README: sección corta «SLA de agentes» junto a «Reporte de agentes con Chatwoot».
- [ ] Tests de ruta (con `obtener_sla` simulado): GET 200 sin consultar; POST muestra filas y KPIs; período vacío; error visible; descarga con nombre y tipo correctos; aparece en navegación e inicio.
- [ ] `py -3 -m pytest tests/test_sla_agentes.py tests/test_sla_agentes_ruta.py -q`
