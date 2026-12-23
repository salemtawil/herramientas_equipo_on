# Informe ejecutivo de Análisis de datos: plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** que desde el análisis se abra un informe ejecutivo imprimible en PDF para gerencia.

**Architecture:** la IA agrega `conclusion_ejecutiva` en la misma llamada. La página de resultados envía, con un formulario oculto, el JSON del análisis a `POST /analisis-datos/informe`, que lo valida y lo muestra con `auditoria_informe.css`. Sin persistencia.

**Tech Stack:** Flask, Jinja, `static/auditoria_informe.css`, `static/auditoria_chats.js` (botón `data-ac-imprimir`).

**Spec:** `docs/superpowers/specs/2026-12-22-analisis-datos-informe-ejecutivo-design.md`

## Global Constraints

- Textos en español. Sin dependencias nuevas. Sin variables de entorno nuevas.
- El JSON recibido tiene un máximo de `MAX_INFORME_BYTES = 2 * 1024 * 1024` caracteres.
- Fecha en la zona `utils.chatwoot_reportes._timezone()`.
- Tablas del anexo con `class="tabla"` (estilo del informe).

## Review Focus

- Un POST al informe con JSON inválido, vacío o sin análisis debe mostrar un mensaje claro con 400, nunca 500. Test en Task 2.
- Perfiles con campos faltantes o tipos raros en el JSON enviado (datos manipulados) deben renderizarse sin excepción. Test en Task 2.
- Si la IA no mandó `conclusion_ejecutiva`, el informe usa el resumen. Test en Task 2.
- Un GET a `/analisis-datos/informe` (recargar la pestaña) debe redirigir a la herramienta. Test en Task 2.
- Un análisis con `texto_libre` (la IA no respondió JSON) debe producir un informe con ese texto como cuerpo. Test en Task 2.

---

### Task 1: Conclusión ejecutiva en el análisis

**Files:**
- Modify: `utils/analisis_datos.py`, `tests/test_analisis_datos.py`

**Interfaces:**
- Produces: `SECCIONES` incluye `("conclusion_ejecutiva", "Conclusión ejecutiva")` como segundo elemento (después de `resumen`); `SECCIONES_TEXTO` la incluye. El prompt pide `conclusion_ejecutiva` como «párrafo de 4 a 6 frases para gerencia, sin tecnicismos, con las cifras clave y qué decidir».

- [ ] **Step 1:** test `test_prompt_pide_conclusion_ejecutiva` (la clave y «gerencia» están en el prompt) y `test_parsear_conclusion_es_texto` (`parsear_analisis({"conclusion_ejecutiva": ["a", "b"]})["conclusion_ejecutiva"] == "a\nb"`).
- [ ] **Step 2:** correr → FAIL.
- [ ] **Step 3:** agregar la sección y la instrucción del prompt.
- [ ] **Step 4:** `python -m pytest tests/test_analisis_datos.py -q` → PASS.
- [ ] **Step 5:** commit `feat: la IA redacta una conclusión ejecutiva`.

### Task 2: Página del informe ejecutivo

**Files:**
- Create: `templates/analisis_datos_informe.html`
- Modify: `tools/analisis_datos.py`, `templates/analisis_datos.html`, `README.md`
- Test: `tests/test_analisis_datos_ruta.py`

**Interfaces:**
- Consumes: `parsear_analisis(dict)`, `SECCIONES` (Task 1).
- Produces:
  - `datos_informe(analisis: dict, perfiles: list, archivos: list[str], pregunta: str, contexto: str) -> str`: JSON que va en el campo oculto `datos`.
  - Endpoint `analisis_datos.informe` en `/analisis-datos/informe`:
    - POST: muestra el informe.
    - GET: `redirect(url_for("analisis_datos.index"))`.
  - `leer_datos_informe(texto: str) -> dict`: lanza `ValueError` con un mensaje legible y devuelve `{"analisis", "perfiles", "archivos", "pregunta", "contexto"}`. Los perfiles salen saneados: cada uno con `nombre`, `filas`, `columnas`, `duplicados` (enteros, 0 si falta) y `detalle` como lista de dicts con las claves del perfil (faltantes = `None`).

- [ ] **Step 1: tests:**
  - `test_resultado_trae_boton_de_informe`: con la IA mockeada, el HTML contiene `action="/analisis-datos/informe"`, `name="datos"` y «Ver informe ejecutivo».
  - `test_sin_analisis_no_hay_boton`: si la IA falla, «Ver informe ejecutivo» no aparece.
  - `test_informe_muestra_conclusion_y_kpis`: POST con datos válidos → 200, aparecen la conclusión, «Descargar PDF», «Indicadores clave» y el nombre del archivo.
  - `test_informe_usa_resumen_si_falta_conclusion`.
  - `test_informe_con_texto_libre`.
  - `test_informe_json_invalido_da_400`: `datos="no json"` y `datos='{"analisis": {}}'` → 400 con «no tiene un análisis válido».
  - `test_informe_perfil_manipulado_no_falla`: un perfil `{"nombre": "x", "detalle": [{"nombre": "c"}]}` → 200.
  - `test_get_informe_redirige`: 302 a `/analisis-datos`.
- [ ] **Step 2:** correr → FAIL.
- [ ] **Step 3: implementar en `tools/analisis_datos.py`:**
  - `datos_informe`, `leer_datos_informe` y la ruta.
  - El informe recibe `generado` (`dd/mm/aaaa HH:MM` en la zona del equipo), `logo=_logo_informe()` (importado perezosamente de `tools.auditoria_chats`, como hace `auditoria_csat`) y los KPI calculados de los perfiles: archivos, tablas, filas totales, duplicados totales y % de celdas vacías.
  - Recuerda la conclusión: si falta `conclusion_ejecutiva`, se usa `resumen`.
- [ ] **Step 4: template del informe.** Sigue la estructura de `auditoria_csat_informe.html`:
  - `informe-barra` con «Descargar PDF» (`data-ac-imprimir`) y «Cerrar».
  - Portada con logo, título, fecha, archivos y pregunta.
  - Secciones: Conclusión ejecutiva, Indicadores clave (`kpis`/`kpi`), Hallazgos principales, Riesgos y calidad de los datos, Recomendaciones y Anexo (una `tabla` por perfil).
  - Nota al pie: cifras calculadas por la app, redacción de la IA, revisar antes de decidir.
  - Script `auditoria_chats.js`.
- [ ] **Step 5: en `analisis_datos.html`, cuando hay análisis:** formulario `method="post" action="{{ url_for('analisis_datos.informe') }}" target="_blank"` con un `<input type="hidden" name="datos">` y el botón «Ver informe ejecutivo» en la barra de acciones del análisis. Agregar una línea al README.
- [ ] **Step 6:** `python -m pytest -q` → toda la suite en verde.
- [ ] **Step 7: navegador.** Con el servidor local de IA simulada, abrir el informe y confirmar portada, secciones y vista de impresión sin el menú.
- [ ] **Step 8:** commit `feat: informe ejecutivo en PDF de Análisis de datos` y push a `main`.
