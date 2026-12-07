# Auditoría de la IA de llamadas — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Herramienta que saca N llamadas aleatorias del Análisis de llamadas de Multiadmin en un rango de fechas y crea un Google Sheet (una fila por criterio) para que shift leaders y managers auditen a la IA.

**Architecture:** Lógica pura en `utils/auditoria_ia_llamadas.py` (listar, muestrear, pedir detalles en paralelo, armar filas, enviar al webhook), blueprint delgado en `tools/auditoria_ia_llamadas.py`, template Jinja, y un Apps Script propio en `apps_script/auditoria_ia_llamadas.gs`.

**Tech Stack:** Flask, requests, pandas (CSV), `concurrent.futures`, Google Apps Script.

**Spec:** `docs/superpowers/specs/2026-12-06-auditoria-ia-llamadas-design.md`

## Global Constraints

- Sin dependencias nuevas.
- Cantidad: 1–100, por defecto 50. Rango máximo: 31 días. Fechas en `CHATWOOT_TIMEZONE` (por defecto `America/Caracas`).
- Excluir llamadas con `sin_conversacion` True y las que no tienen rúbrica en el detalle.
- Nunca escribir en Multiadmin; nunca incluir teléfono, transcripción ni audio (usar `normalizar_resumen` / `cambios_detalle`, que ya anonimizan).
- Variables nuevas: `AUDITORIA_IA_LLAMADAS_WEBHOOK_URL`, `AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN` → `.env.example` y `README.md`.
- Textos de UI en español. Estilos en `static/styles.css`. Tablas dentro de `table-wrap`.
- Commits directos a `main`.

## Review Focus

1. Rango sin llamadas elegibles → mensaje claro, sin crear Sheet.
2. Menos elegibles que N → se usan todas y se avisa «se pidieron 50, hay 32».
3. Un detalle de llamada falla o trae rúbrica vacía → se omite esa llamada, el resto sigue, se informa cuántas fallaron.
4. Webhook sin configurar o con error → la página muestra el resultado y el botón CSV igualmente, con el error en lenguaje claro y sin exponer la URL.
5. Fechas inválidas (hasta < desde, > 31 días, vacías) o cantidad fuera de 1–100 → error de formulario, sin llamar a Multiadmin.

---

### Task 1: Lógica de muestreo y filas

**Files:**
- Create: `utils/auditoria_ia_llamadas.py`
- Modify: `tests/conftest.py` (agregar `"AUDITORIA_IA_"` a `PREFIJOS_DE_CONFIGURACION_REAL`)
- Test: `tests/test_auditoria_ia_llamadas.py`

**Interfaces:**
- Consumes: `utils.multiadmin_llamadas.listar_llamadas(desde_ms, hasta_ms)`, `detalle_llamada(call_id, record_key)`, `MultiadminLlamadasError`; `utils.auditoria_llamadas.normalizar_resumen(item)`, `cambios_detalle(detalle)`.
- Produces:
  - `CANTIDAD_MAX = 100`, `CANTIDAD_DEFAULT = 50`, `DIAS_MAX = 31`
  - `ENCABEZADOS: list[str]` = `["Ticket", "Agente", "Fecha", "Duración (s)", "Tipo", "Motivo", "Puntaje IA general", "Criterio", "Peso %", "Nota IA %", "Justificación IA", "Nota humana %", "¿De acuerdo con la IA?", "Comentario", "Revisor"]`
  - `ENCABEZADOS_COACHING: list[str]` = `["Ticket", "Agente", "Aciertos IA", "Mejoras IA", "Próximas acciones IA"]`
  - `class FormularioInvalido(ValueError)`
  - `validar_formulario(desde: str, hasta: str, cantidad: str, tz_name: str) -> tuple[int, int, int]` → `(desde_ms, hasta_ms, cantidad)`; hasta incluye el día completo (23:59:59.999).
  - `generar_muestra(desde_ms: int, hasta_ms: int, cantidad: int, multiadmin=multiadmin_llamadas, rng=random) -> dict` con claves `llamadas` (lista de dicts = `normalizar_resumen` + `cambios_detalle`), `total_rango`, `elegibles`, `fallidas`.
  - `filas_criterios(llamadas: list[dict], revisor: str, tz_name: str) -> list[list]`
  - `filas_coaching(llamadas: list[dict]) -> list[list]`
  - `nombre_hoja(desde: str, hasta: str, revisor: str) -> str`

- [ ] **Step 1: Escribir los tests que fallan** (cliente Multiadmin falso con `listar_llamadas`/`detalle_llamada` y `random.Random(1)`):
  - `test_validar_formulario_convierte_fechas_en_ms_de_la_zona`: `validar_formulario("2026-12-01", "2026-12-01", "50", "America/Caracas") == (1796097600000, 1796183999999, 50)`.
  - `test_validar_formulario_rechaza` (parametrizado): hasta < desde; 32 días; fecha vacía; cantidad `"0"`, `"101"`, `"abc"` → `FormularioInvalido`.
  - `test_generar_muestra_pide_dia_por_dia_y_excluye_sin_conversacion`: 3 días, cada uno devuelve 2 llamadas, una con `durationSec: 30` → `total_rango == 6`, `elegibles == 3`, y el falso recibió 3 llamadas a `listar_llamadas`.
  - `test_generar_muestra_toma_cantidad_al_azar`: 10 elegibles, cantidad 4 → `len(llamadas) == 4`, sin repetidos.
  - `test_generar_muestra_con_menos_elegibles_que_cantidad_usa_todas`: 3 elegibles, cantidad 50 → 3.
  - `test_detalle_fallido_o_sin_rubrica_se_omite`: un detalle lanza `MultiadminLlamadasError`, otro trae `rubric.items == []` → `fallidas == 2` y ninguna de esas en `llamadas`.
  - `test_filas_criterios_una_fila_por_criterio`: llamada con 2 criterios → 2 filas de `len(ENCABEZADOS)`; columnas humanas `""`, Revisor = revisor; Fecha formateada `dd/mm/aaaa hh:mm` en la zona.
  - `test_nombre_hoja`: `nombre_hoja("2026-12-01", "2026-12-05", "María") == "Auditoría IA llamadas 01/12–05/12 · María"`; sin revisor no lleva `" · "`.

- [ ] **Step 2: Correr y ver que fallan**
  Run: `python -m pytest tests/test_auditoria_ia_llamadas.py -q` → FAIL (módulo no existe).

- [ ] **Step 3: Implementar `utils/auditoria_ia_llamadas.py`**
  Listar días en paralelo y detalles en paralelo con `ThreadPoolExecutor(max_workers=8)`; un día que falla con `MultiadminLlamadasError` corta todo (se relanza: sin la lista completa el muestreo no es aleatorio). Muestrear con `rng.sample` sobre las elegibles, ordenar el resultado por fecha.

- [ ] **Step 4: Correr y ver que pasan**
  Run: `python -m pytest tests/test_auditoria_ia_llamadas.py tests/test_multiadmin_llamadas.py -q` → PASS.

- [ ] **Step 5: Commit** — `feat: muestreo de llamadas para auditar la IA de Multiadmin`

### Task 2: Envío al webhook y CSV

**Files:**
- Modify: `utils/auditoria_ia_llamadas.py`
- Test: `tests/test_auditoria_ia_llamadas.py`

**Interfaces:**
- Produces:
  - `webhook_configurado() -> bool`
  - `enviar_a_sheets(nombre: str, filas: list[list], filas_coach: list[list], post=requests.post) -> str` (URL del Sheet). Payload: `{"webhook_token", "sheet_name", "headers": ENCABEZADOS, "rows", "coaching_headers": ENCABEZADOS_COACHING, "coaching_rows"}`. Lanza `RuntimeError` con mensaje para el usuario; mismos casos y textos que `tools/usuarios_a_sheets.enviar_a_apps_script` (timeout, conexión, 401/403, 404, otro estado, no JSON, `ok: false`) adaptando la variable nombrada.
  - `csv_bytes(filas: list[list]) -> bytes` (UTF-8 con BOM, `ENCABEZADOS` como cabecera).

- [ ] **Step 1: Tests que fallan:**
  - `test_enviar_sin_url_lanza_runtimeerror` (mensaje menciona `AUDITORIA_IA_LLAMADAS_WEBHOOK_URL`).
  - `test_enviar_manda_payload_y_devuelve_url`: `post` falso devuelve 200 `{"ok": true, "spreadsheet_url": "https://x"}` → `"https://x"`; el payload trae token y `coaching_rows`.
  - `test_enviar_error_no_expone_url` (403 → mensaje sin la URL del webhook).
  - `test_csv_bytes_empieza_con_bom_y_encabezados`.
- [ ] **Step 2:** Run: `python -m pytest tests/test_auditoria_ia_llamadas.py -q` → FAIL.
- [ ] **Step 3:** Implementar las tres funciones.
- [ ] **Step 4:** Run lo mismo → PASS.
- [ ] **Step 5: Commit** — `feat: envío de la auditoría de llamadas a Google Sheets`

### Task 3: Blueprint, template y navegación

**Files:**
- Create: `tools/auditoria_ia_llamadas.py`, `templates/auditoria_ia_llamadas.html`, `tests/test_auditoria_ia_llamadas_ruta.py`
- Modify: `app.py` (import + `register_blueprint`), `utils/navegacion.py` (entrada en «Calidad», icono `"llamada"`, título «Auditoría IA de llamadas», descripción «Saca llamadas al azar analizadas por la IA de Multiadmin y crea un Google Sheet para revisarlas.»), `static/styles.css` (solo si hace falta algo que no exista)

**Interfaces:**
- Consumes: todo lo de Tasks 1–2; `utils.estado_temporal.guardar_estado_temporal/cargar_estado_temporal` (namespace `"auditoria_ia_llamadas"`, salt `"auditoria-ia-llamadas"`, `secret_key=current_app.secret_key`).
- Produces: blueprint `auditoria_ia_llamadas_bp`, prefijo `/auditoria-ia-llamadas`:
  - `GET /` → endpoint `auditoria_ia_llamadas.index`: formulario (desde/hasta por defecto ayer, cantidad 50, «Asignado a»).
  - `POST /generar` → valida, genera muestra, intenta Sheet si `webhook_configurado()`, guarda las filas en estado temporal y renderiza resultado: enlace al Sheet o error, resumen (en el rango / elegibles / muestreadas / fallidas), vista previa en `table-wrap`, botón CSV.
  - `POST /descargar` (campo `estado`) → CSV `auditoria_ia_llamadas.csv`; estado vencido → vuelve al formulario con aviso.

- [ ] **Step 1: Tests que fallan** (cliente de Flask; `monkeypatch` sobre `generar_muestra` y `enviar_a_sheets` en el módulo del blueprint):
  - `test_get_muestra_formulario` → 200, contiene «Auditoría IA de llamadas».
  - `test_post_formulario_invalido_no_llama_a_multiadmin` → 200 con el mensaje de error; el falso de `generar_muestra` no fue llamado.
  - `test_post_sin_webhook_muestra_resultado_y_csv` → contiene el resumen y el formulario de descarga.
  - `test_post_con_webhook_muestra_enlace` → contiene `https://docs.google.com/fake`.
  - `test_post_sin_elegibles_avisa` → «No hay llamadas con conversación en ese rango».
  - `test_descargar_devuelve_csv` (usa el `estado` del HTML anterior) → `text/csv`, empieza con BOM.
  - `test_navegacion_incluye_la_herramienta` → `GET /` del inicio contiene el enlace.
- [ ] **Step 2:** Run: `python -m pytest tests/test_auditoria_ia_llamadas_ruta.py -q` → FAIL.
- [ ] **Step 3:** Implementar blueprint, template (extiende `base.html`, mismas clases que `usuarios_a_sheets.html`) y registro.
- [ ] **Step 4:** Run: `python -m pytest -q` → toda la suite PASS.
- [ ] **Step 5: Commit** — `feat: herramienta Auditoría IA de llamadas`

### Task 4: Apps Script y documentación

**Files:**
- Create: `apps_script/auditoria_ia_llamadas.gs`
- Modify: `.env.example`, `README.md`

**Interfaces:**
- Consumes: payload de Task 2. Responde `{"ok": true, "spreadsheet_url", "spreadsheet_name"}` o `{"ok": false, "error"}`.

- [ ] **Step 1:** Escribir `doPost(e)`: constantes `WEBHOOK_TOKEN` (Script Properties `WEBHOOK_TOKEN`) y `CARPETA_ID` (Script Properties, opcional). Crea spreadsheet nuevo, hoja «Auditoría» con encabezados + filas, congela fila 1, encabezado en negrita con fondo, validación lista `Sí / Parcial / No` en «¿De acuerdo con la IA?», validación numérica 0–100 en «Nota humana %», protección con advertencia sobre columnas A–K, fondo alterno por Ticket, ajuste de texto en «Justificación IA»; segunda hoja «Coaching IA»; mueve el archivo a `CARPETA_ID` si existe.
- [ ] **Step 2:** `.env.example`: las dos variables con comentario; `README.md`: sección de la herramienta con pasos para publicar el script (Implementar → App web → Ejecutar como yo → Cualquier usuario → copiar URL `/exec`; Script Property `WEBHOOK_TOKEN` igual a la variable).
- [ ] **Step 3: Commit** — `docs: Apps Script y configuración de la Auditoría IA de llamadas`

### Task 5: Validación manual

- [ ] `python -m pytest -q` → PASS.
- [ ] Levantar la app (preview), abrir `/auditoria-ia-llamadas`, generar con un rango de 1 día y cantidad 5 contra Multiadmin real (solo lectura), revisar resultado, descargar CSV, comprobar navegación y vista en ventana angosta.
