# NPS: informe ejecutivo con IA — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generar desde NPS por sistema un informe ejecutivo, semanal o mensual, redactado por Gemini con un criterio versionado. Se guarda en Supabase y se puede imprimir como PDF.

**Architecture:**
- Funciones puras (`utils/nps_informe.py`) arman los periodos, los números, los comentarios y el prompt, y validan la respuesta.
- Un cliente pequeño de Gemini en JSON (`utils/nps_gemini.py`).
- Un almacén (`utils/nps_informe_store.py`) en Supabase y en memoria.
- Rutas nuevas en `tools/nps_sistemas.py`.
- Dos plantillas nuevas: la del criterio y la del informe imprimible.

**Tech Stack:** Flask, Jinja, requests, supabase-py y pytest. No se agregan dependencias.

**Spec:** `docs/superpowers/specs/2026-11-30-nps-informe-ia-design.md`

## Global Constraints

- **Gemini:**
  - Clave: `GEMINI_API_KEY`.
  - Modelo: `GEMINI_WEEKLY_REPORT_MODEL`, con `gemini-2.5-flash` por defecto.
  - Respuesta con `responseMimeType: application/json` y timeout de 40 s.
- **Comentarios:** se pasan por `anonimizar()` y se recortan a 300 caracteres. Máximo 400 por informe, en este orden: detractores, pasivos, promotores.
- **Periodos:**
  - Semanal: se elige entre las últimas 12 semanas completas. La tendencia es de 8 semanas.
  - Mensual: se elige entre los últimos 6 meses completos. La tendencia es de 6 meses.
  - Hora de `America/New_York`.
- **Tablas:** `nps_ai_criteria` y `nps_ai_reports`, con RLS activado sin políticas.
- **Modo prueba:** usa Gemini real, pero guarda solo en memoria.

## Review Focus

1. Si Gemini devuelve JSON inválido, sin campos o con sistemas desconocidos, el informe no se guarda o se muestra con campos vacíos, sin error 500. *(Tarea 1)*
2. Un mes con 31 días o que cruza el cambio de horario de verano empieza el día 1 a las 00:00 y termina el último día a las 23:59 en Nueva York. *(Tarea 1)*
3. Si ningún sistema tiene comentarios, el prompt se arma igual y lo indica. *(Tarea 1)*
4. Si falla Multiadmin para todos los sistemas, no se llama a Gemini y no se guarda nada. *(Tarea 3)*
5. Si se abre un id de informe que no existe, responde 404. *(Tarea 3)*

---

### Task 1: Lógica del informe y cliente Gemini

**Files:**
- Create: `utils/nps_informe.py`
- Create: `utils/nps_gemini.py`
- Test: `tests/test_nps_informe.py`

**Interfaces — Produces:**

| Función | Qué hace |
|---|---|
| `periodos_disponibles(tipo, ahora=None)` | devuelve `[{"inicio": date, "fin": date, "etiqueta": str}]`, del más reciente al más antiguo |
| `periodo_anterior(tipo, inicio)` | devuelve `(inicio, fin)` del periodo anterior |
| `serie_tendencia(tipo, inicio)` | devuelve `[(inicio, fin, etiqueta)]` con los periodos de tendencia, el actual incluido al final |
| `rango_total_ms(tipo, inicio)` | devuelve `(desde_ms, hasta_ms)` que cubre la tendencia, el periodo y su anterior |
| `construir_datos(tipo, inicio, por_sistema)` | devuelve un dict serializable con `sistemas` (`clave`, `nombre`, `error`, `actual`, `anterior`, `variacion`, `tendencia: [nps]`), `total`, `etiquetas_tendencia`, `periodo` y `comentarios_enviados` |
| `seleccionar_comentarios(por_sistema, inicio_ms, fin_ms)` | devuelve una lista de `{"sistema", "categoria", "puntaje", "texto"}` |
| `CRITERIO_BASE: str` | el criterio por defecto |
| `construir_prompt(criterio, datos, comentarios)` | devuelve el texto que se manda a Gemini |
| `validar_analisis(data, claves_validas)` | devuelve un dict con las 5 llaves del spec, ya saneado |
| `nps_gemini.generar_json(prompt, sistema)` | devuelve `(dict, modelo)` o lanza `GeminiError` |
| `nps_gemini.config()` | devuelve `{"api_key", "model", "activa"}` |

- [ ] Pruebas:
  - Periodos semanales y mensuales, el anterior (incluido el mes de enero contra diciembre) y el rango de un mes en hora de Nueva York.
  - El tope de comentarios y su prioridad.
  - Que no aparezcan teléfonos en los comentarios.
  - `validar_analisis` con un JSON incompleto o con un sistema desconocido.
  - `generar_json` con 200, 429, sin clave y con texto que no es JSON, usando `requests` simulado.
- [ ] Implementar.
- [ ] `grafico_lineas` de `utils/panel_auditorias_graficos.py` acepta `y_min` e `y_max` opcionales para la escala de NPS (de −100 a 100). Sin esos argumentos se comporta igual que antes.

### Task 2: Almacén y SQL

**Files:**
- Create: `utils/nps_informe_store.py`
- Create: `supabase_nps_ai.sql`
- Test: `tests/test_nps_informe.py`

**Produces:**
- `SupabaseNpsInformeStore.from_env()` y `MemoriaNpsInformeStore()`.
- Métodos de criterios:
  - `criterio_activo() -> fila | None`
  - `versiones_criterio() -> list`, de la más nueva a la más antigua.
  - `guardar_criterio(texto, creado_por) -> fila`: crea la versión siguiente y la activa.
  - `activar_criterio(version) -> fila | None`
- Métodos de informes:
  - `guardar_informe(fila) -> fila` (con `id`)
  - `obtener_informe(id) -> fila | None`
  - `listar_informes(limite=20) -> list`
- Errores: `NpsInformeError` y `NpsInformeConfigError`.

- [ ] Pruebas del almacén en memoria: versiones correlativas, una sola activa y activar una versión anterior.
- [ ] Implementar siguiendo el patrón de `nps_seguimiento_store.py`. En Supabase, activar una versión se hace en dos pasos: primero se desactivan todas y luego se activa esa.

### Task 3: Rutas, plantillas y sección

**Files:**
- Modify: `tools/nps_sistemas.py`, `templates/nps_sistemas.html`, `static/auditoria_informe.css`, `static/styles.css`, `app.py` (versiones de los archivos estáticos), `README.md`
- Create: `templates/nps_criterio.html`, `templates/nps_informe.html`

**Rutas:**
- `GET /nps-sistemas/criterio`
- `POST /nps-sistemas/criterio` (guardar una versión nueva)
- `POST /nps-sistemas/criterio/<int:version>/activar`
- `POST /nps-sistemas/informes` (generar)
- `GET /nps-sistemas/informes/<id>`

En todas se arrastra `prueba=1` cuando corresponde.

- [ ] Pruebas de ruta, con `listar_todos`, `generar_json` y el almacén simulados:
  - Generar guarda y redirige al informe.
  - El informe muestra el NPS calculado y el resumen de la IA.
  - Un error de Gemini no guarda y avisa.
  - Si todos los sistemas fallan, no se llama a Gemini.
  - Un id inexistente da 404.
  - Guardar el criterio crea la versión 1, y después la 2 queda activa.
  - En Modo prueba no se toca Supabase.
- [ ] Implementar y correr `pytest -q` completo.

### Task 4: Verificación y commit

- [ ] Abrir `/nps-sistemas/criterio` y un informe en Modo prueba con Gemini simulado o real, y revisar la vista de impresión.
- [ ] Hacer commit y push a `main`, como prefiere el usuario.
