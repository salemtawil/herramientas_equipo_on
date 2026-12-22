# Análisis de datos con IA: plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** página `/analisis-datos` donde se suben CSV/XLSX/DOCX/PDF/TXT y la IA devuelve un análisis en seis secciones, apoyado en un perfil exacto calculado con pandas.

**Architecture:** lógica pura en `utils/analisis_datos.py` (lectura, perfil, prompt, parseo, Markdown); blueprint en `tools/analisis_datos.py` que llama al proveedor de IA del Informe semanal; template Jinja server-rendered. Sin persistencia.

**Tech Stack:** Flask, pandas, pypdf (ya), openpyxl (nueva), zipfile/xml de la stdlib para DOCX.

**Spec:** `docs/superpowers/specs/2026-12-22-analisis-datos-design.md`

## Global Constraints

- Textos de UI en español; estilos compartidos en `static/styles.css`, sin CSS grande embebido.
- Toda tabla dentro de `<div class="table-wrap">`.
- Límite de subida: `MAX_TOTAL_BYTES = 4 * 1024 * 1024` (4 MB en total), máximo `MAX_ARCHIVOS = 5`.
- Muestra: `MAX_FILAS_MUESTRA = 30` filas por tabla. Prompt total: `MAX_PROMPT_CHARS = 60000`.
- No se guarda nada (ni Supabase ni disco). Ninguna variable de entorno nueva.
- No cambiar el comportamiento del Informe semanal.
- Tests con `unittest` como el resto de `tests/`; la red está bloqueada por `conftest.py`, así que toda llamada a IA se mockea.

## Review Focus

- PDF escaneado (sin texto extraíble) → aviso «no se pudo extraer texto», el resto sigue. Test en Task 1.
- La IA devuelve JSON con ```` ```json ```` o texto no-JSON → se muestra igual (texto libre), sin 500. Test en Task 3.
- IA sin configurar o con error 429/5xx → la página muestra el perfil y un aviso, no falla. Test en Task 4.
- CSV grande (5.000 filas, celdas largas) → el prompt no supera `MAX_PROMPT_CHARS`. Test en Task 3.
- Columna totalmente vacía o con tipos mezclados → el perfil no lanza excepción y no deja `NaN` en la salida (usa `None`). Test en Task 2.

---

### Task 1: Lectura de archivos

**Files:**
- Create: `utils/analisis_datos.py`
- Modify: `requirements.txt` (agregar `openpyxl`)
- Test: `tests/test_analisis_datos.py`

**Interfaces:**
- Consumes: `utils.archivos._leer_csv_desde_bytes(contenido) -> DataFrame`; `tools.informe_semanal_cs.extract_text_from_pdf(contenido, nombre) -> (texto, aviso)`, `decodificar_texto(bytes) -> str`.
- Produces: `leer_archivos(files: list[FileStorage]) -> dict` con `{"tablas": [{"nombre": str, "df": DataFrame}], "textos": [{"nombre": str, "texto": str}], "avisos": [str]}`. Lanza `ValueError("Sube al menos un archivo.")` si no llega ninguno con nombre.

- [ ] **Step 1: Instalar openpyxl** — `venv/Scripts/pip install openpyxl` y agregar `openpyxl` a `requirements.txt`.

- [ ] **Step 2: Write the failing tests** (en `AnalisisLecturaTests`, construyendo `FileStorage(stream=io.BytesIO(...), filename=...)`):

```python
def test_csv_con_punto_y_coma_es_tabla(self):
    r = leer_archivos([fs("a.csv", "agente;nota\nAna;5\nLuis;3\n".encode("latin-1"))])
    self.assertEqual(r["tablas"][0]["nombre"], "a.csv")
    self.assertEqual(list(r["tablas"][0]["df"].columns), ["agente", "nota"])

def test_xlsx_cada_hoja_es_una_tabla(self):   # crear con pandas.ExcelWriter en BytesIO, hojas "Ene" y "Feb"
    nombres = [t["nombre"] for t in leer_archivos([fs("b.xlsx", xlsx)])["tablas"]]
    self.assertEqual(nombres, ["b.xlsx · Ene", "b.xlsx · Feb"])

def test_docx_extrae_parrafos(self):          # zip mínimo con word/document.xml de dos <w:p>
    r = leer_archivos([fs("c.docx", docx)])
    self.assertIn("Hola", r["textos"][0]["texto"]); self.assertIn("Mundo", r["textos"][0]["texto"])

def test_doc_viejo_da_aviso(self):
    self.assertIn("guárdalo como .docx", leer_archivos([fs("d.doc", b"\xd0\xcf")])["avisos"][0])

def test_pdf_sin_texto_da_aviso(self):        # patch extract_text_from_pdf -> ("", "e.pdf: no se pudo extraer texto del PDF.")
    r = leer_archivos([fs("e.pdf", b"%PDF")]); self.assertEqual(r["textos"], []); self.assertTrue(r["avisos"])

def test_supera_limite_total_omite_archivo(self):  # dos archivos de 3 MB
    r = leer_archivos([fs("x.txt", b"a" * 3_000_000), fs("y.txt", b"b" * 3_000_000)])
    self.assertEqual(len(r["textos"]), 1); self.assertIn("4 MB", r["avisos"][0])

def test_sin_archivos_lanza_error(self):
    with self.assertRaises(ValueError): leer_archivos([])
```

- [ ] **Step 3: Run** `venv/Scripts/python -m pytest tests/test_analisis_datos.py -q` → FAIL (import error).

- [ ] **Step 4: Implement `leer_archivos`** — por extensión: `.csv/.tsv` → tabla; `.xlsx` → `pd.read_excel(io.BytesIO(c), sheet_name=None)`, nombre `"{archivo} · {hoja}"`, hojas vacías se saltan; `.docx` → `zipfile` + `xml.etree` sobre `word/document.xml`, un párrafo por línea (texto de los `w:t` de cada `w:p`); `.pdf` → `extract_text_from_pdf`; `.txt/.md/.json/.log` → `decodificar_texto`; `.doc` → aviso `"{n}: formato .doc antiguo; guárdalo como .docx y vuelve a subirlo."`; otro → aviso de no soportado. Más de `MAX_ARCHIVOS` o al pasar `MAX_TOTAL_BYTES` acumulado → se omite con aviso `"{n}: se omitió porque se superó el límite de 4 MB en total."`. Errores de un archivo → aviso vía `mensaje_error_publico`, sigue con el resto.

- [ ] **Step 5: Run** tests → PASS.

- [ ] **Step 6: Commit** `feat: lectura de CSV, XLSX, DOCX, PDF y TXT para Análisis de datos`.

### Task 2: Perfil exacto de cada tabla

**Files:**
- Modify: `utils/analisis_datos.py`
- Test: `tests/test_analisis_datos.py`

**Interfaces:**
- Produces: `perfilar_tabla(nombre: str, df: DataFrame) -> dict` = `{"nombre", "filas": int, "columnas": int, "duplicados": int, "detalle": [col]}` donde cada `col` = `{"nombre", "tipo": "número"|"fecha"|"texto"|"vacía", "vacios": int, "vacios_pct": float(1 decimal), "unicos": int, "min", "max", "promedio", "mediana", "suma", "top": [[valor:str, cantidad:int]]}`; los campos que no aplican valen `None`. Fechas en ISO `YYYY-MM-DD`. Todo valor es serializable a JSON (sin `NaN`, sin tipos numpy).
- Produces: `muestra_texto(df: DataFrame, max_filas: int = MAX_FILAS_MUESTRA) -> str` (CSV de las primeras filas, celdas recortadas a 200 caracteres).

- [ ] **Step 1: Write the failing tests:**

```python
def test_perfil_numero_texto_y_duplicados(self):
    df = pd.DataFrame({"agente": ["Ana", "Ana", "Luis", "Ana"], "nota": ["5", "5", "3", "4,5"]})
    p = perfilar_tabla("t", df)
    self.assertEqual((p["filas"], p["columnas"], p["duplicados"]), (4, 2, 1))
    nota = p["detalle"][1]
    self.assertEqual(nota["tipo"], "número"); self.assertEqual(nota["max"], 5.0); self.assertEqual(nota["suma"], 17.5)
    self.assertEqual(p["detalle"][0]["top"][0], ["Ana", 3])

def test_perfil_fecha(self):
    p = perfilar_tabla("t", pd.DataFrame({"f": ["01/12/2026", "15/12/2026"]}))
    self.assertEqual((p["detalle"][0]["tipo"], p["detalle"][0]["min"], p["detalle"][0]["max"]), ("fecha", "2026-12-01", "2026-12-15"))

def test_columna_vacia_y_mezclada_sin_nan(self):
    p = perfilar_tabla("t", pd.DataFrame({"v": [None, None], "m": ["1", "hola"]}))
    self.assertEqual(p["detalle"][0]["tipo"], "vacía"); self.assertEqual(p["detalle"][1]["tipo"], "texto")
    json.dumps(p, allow_nan=False)   # no debe lanzar

def test_muestra_limita_filas(self):
    texto = muestra_texto(pd.DataFrame({"a": range(100)}), max_filas=30)
    self.assertEqual(len(texto.strip().splitlines()), 31)   # encabezado + 30
```

- [ ] **Step 2: Run** → FAIL.

- [ ] **Step 3: Implement** — regla de tipo sobre los valores no vacíos: «número» si ≥90 % convierte con `pd.to_numeric` (antes, en texto, quitar espacios y cambiar `,` decimal por `.` cuando no hay `.`); si no, «fecha» si ≥90 % convierte con `pd.to_datetime(errors="coerce", dayfirst=True)`; si no hay valores no vacíos, «vacía»; si no, «texto». `top`: los 5 más frecuentes (en todas las columnas con tipo distinto de «vacía»). Redondear floats a 2 decimales.

- [ ] **Step 4: Run** → PASS.

- [ ] **Step 5: Commit** `feat: perfil exacto de tablas para Análisis de datos`.

### Task 3: Prompt, parseo de la respuesta y Markdown

**Files:**
- Modify: `utils/analisis_datos.py`
- Modify: `tools/informe_semanal_cs.py` (parámetro `sistema`)
- Test: `tests/test_analisis_datos.py`, `tests/test_informe_semanal_cs.py` debe seguir pasando

**Interfaces:**
- Consumes: `perfilar_tabla`, `muestra_texto` (Task 2).
- Produces:
  - `SECCIONES = [("resumen", "Resumen"), ("respuesta_pregunta", "Respuesta a tu pregunta"), ("hallazgos", "Hallazgos clave"), ("calidad_datos", "Calidad de los datos"), ("conclusiones", "Conclusiones"), ("recomendaciones", "Recomendaciones")]`
  - `construir_prompt(perfiles: list[dict], muestras: dict[str, str], textos: list[dict], pregunta: str = "", contexto: str = "") -> str` — nunca más de `MAX_PROMPT_CHARS`; recorta primero los textos, luego las muestras, nunca los perfiles.
  - `parsear_analisis(texto: str) -> dict` — `resumen` y `respuesta_pregunta` son `str`, el resto `list[str]`; si no es JSON válido devuelve `{"texto_libre": texto}`.
  - `analisis_a_markdown(analisis: dict, perfiles: list[dict]) -> str`.
  - En `tools/informe_semanal_cs.py`: `SISTEMA_INFORME` (el texto actual) y `generate_weekly_report_{openai,gemini,ollama}(prompt, config, sistema=SISTEMA_INFORME)`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_prompt_pide_json_y_no_inventar(self):
    p = construir_prompt([perfil], {"t": "a,b\n1,2"}, [], pregunta="¿quién bajó?")
    for clave, _ in SECCIONES: self.assertIn(clave, p)
    self.assertIn("No inventes cifras", p); self.assertIn("¿quién bajó?", p)

def test_prompt_respeta_tope_con_csv_grande(self):
    df = pd.DataFrame({"t": ["x" * 500] * 5000, "n": range(5000)})
    p = construir_prompt([perfilar_tabla("g", df)], {"g": muestra_texto(df)}, [{"nombre": "d", "texto": "y" * 200000}])
    self.assertLessEqual(len(p), MAX_PROMPT_CHARS); self.assertIn('"filas": 5000', p)

def test_parsear_json_con_bloque_de_codigo(self):
    a = parsear_analisis('```json\n{"resumen": "R", "hallazgos": ["h1"]}\n```')
    self.assertEqual(a["resumen"], "R"); self.assertEqual(a["hallazgos"], ["h1"]); self.assertEqual(a["conclusiones"], [])

def test_parsear_texto_libre(self):
    self.assertEqual(parsear_analisis("no es json"), {"texto_libre": "no es json"})

def test_markdown_incluye_secciones_y_perfil(self):
    md = analisis_a_markdown({"resumen": "R", "hallazgos": ["h1"], "respuesta_pregunta": "", "calidad_datos": [], "conclusiones": [], "recomendaciones": []}, [perfil])
    self.assertIn("## Resumen", md); self.assertIn("- h1", md); self.assertNotIn("Respuesta a tu pregunta", md)
```

y en `tests/test_informe_semanal_cs.py` un test que llama `generate_weekly_report_gemini("p", config, sistema="S")` con `requests.post` mockeado y comprueba que `systemInstruction.parts[0].text == "S"`.

- [ ] **Step 2: Run** → FAIL.

- [ ] **Step 3: Implement** — el prompt incluye los perfiles como JSON (`json.dumps(..., ensure_ascii=False, indent=1)`), luego muestras y textos, y pide responder SOLO un objeto JSON con las claves de `SECCIONES`, en español, citando cifras del perfil, sin inventar; `respuesta_pregunta` vacía si no hubo pregunta. Parseo: reutilizar el saneado de fences de `utils.ia_chat._parsear_contenido` (capturar `IARespuestaError` → texto libre); normalizar tipos (lista de cosas no-str → `str(x)`). Markdown: omite secciones vacías y termina con `## Perfil de los datos` (por tabla: filas, columnas, duplicados y una tabla Markdown columna/tipo/vacíos/mín/máx/promedio).

- [ ] **Step 4: Run** `venv/Scripts/python -m pytest tests/test_analisis_datos.py tests/test_informe_semanal_cs.py -q` → PASS.

- [ ] **Step 5: Commit** `feat: prompt y parseo del análisis con IA`.

### Task 4: Página, navegación y estilos

**Files:**
- Create: `tools/analisis_datos.py`, `templates/analisis_datos.html`
- Modify: `app.py` (import + `register_blueprint`), `utils/navegacion.py`, `static/styles.css`, `README.md`
- Test: `tests/test_analisis_datos_ruta.py`

**Interfaces:**
- Consumes: todo lo anterior; `tools.informe_semanal_cs.obtener_ia_config()`, `obtener_estado_ia()`, `generate_weekly_report_{openai,gemini,ollama}(..., sistema=...)`.
- Produces: blueprint `analisis_datos_bp`, endpoint `analisis_datos.index` en `/analisis-datos` (GET y POST). Entrada en `HERRAMIENTAS`: grupo `"Datos"`, título `"Análisis de datos"`, icono `"reporte"`, descripción `"Sube CSV, Excel, Word o PDF y la IA analiza los datos con cifras exactas."`, `prefijo: None`.

- [ ] **Step 1: Write the failing tests** (patch `tools.analisis_datos.generar_texto_ia`):

```python
def test_get_muestra_formulario(self):
    r = self.client.get("/analisis-datos"); self.assertEqual(r.status_code, 200); self.assertIn("Analizar", r.get_data(as_text=True))

def test_post_muestra_secciones_y_perfil(self):   # generar_texto_ia -> '{"resumen": "Todo bien", "hallazgos": ["Ana lidera"]}'
    html = post({"archivos": [(io.BytesIO(b"agente,nota\nAna,5\n"), "a.csv")], "pregunta": ""})
    self.assertIn("Todo bien", html); self.assertIn("Ana lidera", html); self.assertIn("table-wrap", html)

def test_ia_con_error_muestra_perfil_y_aviso(self):  # generar_texto_ia lanza ValueError("Gemini respondió límite de uso")
    html = post(...); self.assertIn("límite de uso", html); self.assertIn("agente", html)

def test_post_sin_archivos_avisa(self):
    self.assertIn("Sube al menos un archivo", post({}))

def test_aparece_en_navegacion(self):
    self.assertIn("/analisis-datos", self.client.get("/").get_data(as_text=True))
```

- [ ] **Step 2: Run** → FAIL.

- [ ] **Step 3: Implement `tools/analisis_datos.py`** — `generar_texto_ia(prompt: str) -> str` despacha según `obtener_ia_config()["provider"]` a la función del Informe semanal con `sistema="Eres un analista de datos senior. Respondes en español, con cifras exactas y sin inventar."`; con proveedor `"none"` lanza `ValueError("IA sin configurar: define GEMINI_API_KEY (u OPENAI_API_KEY) para obtener el análisis. Abajo tienes el perfil calculado.")`. La vista: GET → formulario + estado de IA; POST → `leer_archivos` → perfiles + muestras → `construir_prompt` → `generar_texto_ia` (excepción → aviso, análisis `None`) → `parsear_analisis` → `analisis_a_markdown`. Errores de lectura → `advertencia`.

- [ ] **Step 4: Implement `templates/analisis_datos.html`** con los macros de `_pagina.html` (`encabezado`, `mensajes`, `como_funciona`):
  - Formulario `multipart` con `data-processing-message="Analizando los datos..."`: `input[type=file][name=archivos][multiple]` con `accept=".csv,.tsv,.xlsx,.docx,.pdf,.txt,.md,.json,.log"`, `textarea[name=pregunta]`, `input[name=contexto]`, ayuda «Hasta 5 archivos y 4 MB en total» y el botón «Analizar».
  - Avisos de lectura.
  - Una tarjeta por sección no vacía, o un `<pre>` con `texto_libre`.
  - Por cada perfil, un KPI con filas, columnas y duplicados, y su tabla dentro de `table-wrap`.
  - Un `<textarea hidden id="analisis-md">` con el Markdown y los botones «Copiar análisis» y «Descargar .md» (`analisis_datos.md`). El script es corto, copiado del patrón de `informe_semanal_cs.html`.
  - Las clases nuevas van en `static/styles.css` con prefijo `.analisis-datos-`, y las grids usan `flex-wrap`/`minmax`.

- [ ] **Step 5: Registrar** el blueprint en `app.py`, la entrada en `utils/navegacion.py` y una sección `## Análisis de datos` en `README.md` (qué hace, formatos, el límite de 4 MB, que usa la IA de `WEEKLY_REPORT_AI_PROVIDER` y la nueva dependencia `openpyxl`).

- [ ] **Step 6: Run** `venv/Scripts/python -m pytest -q` → toda la suite en verde.

- [ ] **Step 7: Verificar en el navegador:**
  - Levantar el dev server, subir un CSV y un PDF y confirmar las tarjetas, el perfil, la descarga y que la navegación no se rompió.
  - Revisar en una ventana angosta (375 px): sin scroll horizontal global.
  - La IA real usa `.env` de producción: es solo lectura de Gemini, aceptable.

- [ ] **Step 8: Commit** `feat: herramienta Análisis de datos con IA` y push a `main`.
