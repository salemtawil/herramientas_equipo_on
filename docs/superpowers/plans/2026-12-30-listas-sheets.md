# Listas en Sheets — plan de implementación

**Goal:** herramienta `/listas-sheets` para guardar y seguir a mano links de Google Sheets.
**Architecture:** lógica y almacén en `utils/listas_sheets.py` (Supabase, más memoria para pruebas), blueprint en `tools/listas_sheets.py`, un template Jinja. Mismo patrón que `utils/regiones_timezone.py` y `/usuarios-a-sheets/regiones`.
**Tech Stack:** Flask, Jinja, supabase-py, pytest. Sin dependencias ni variables nuevas.
**Spec:** `docs/superpowers/specs/2026-12-30-listas-sheets-design.md`

## Global Constraints
- El árbol de trabajo tiene cambios sin commitear de SLA de agentes (`app.py`, `README.md`, `static/styles.css`, `tests/test_navegacion_responsive.py`, `tests/test_endurecimiento_5a.py`, `*sla*`): conservarlos. Nada de `git stash/checkout/restore/commit`.
- No tocar Supabase real: pruebas con `MemoriaListasStore` y mocks. No arrancar la app con el `.env` local.
- Textos de UI en español. Reutilizar clases CSS existentes; sin scripts en línea.

## Review Focus
- Link con espacios alrededor, `/u/1/d/`, `?usp=sharing` o `#gid=…` → se acepta y se normaliza.
- `javascript:`, otro dominio (`docs.google.com.evil.com`), Google Docs o link publicado `/d/e/2PACX…` → se rechaza y no se pierde lo escrito.
- El mismo Sheet pegado dos veces, o a la vez por dos personas (error 23505) → aviso de duplicado, no error genérico.
- Editar una lista con el link de otra → duplicado; editarla con su propio link → permitido.
- Nombre con HTML → sale escapado.

### Task 1: lógica y almacén
**Files:** crear `utils/listas_sheets.py`, `supabase_listas_sheets.sql`, `tests/test_listas_sheets.py`.

**Produces:**
- `ESTADOS = {"pendiente": "Pendiente", "en_uso": "En uso", "terminada": "Terminada", "archivada": "Archivada"}`; `FILTROS_ESTADO` = `{"activas": "Todas menos archivadas", **ESTADOS, "todas": "Todas"}`; `DIAS_OLVIDADA = 7`; `TABLA = "listas_sheets"`.
- `ListasError(Exception)`, `ListasConfigError(ListasError)`, `ListaDuplicada(ListasError)`.
- `normalizar_link(texto) -> tuple[str, str]` → `(sheet_id, url)`; `ValueError` con mensaje para el usuario si no vale. Usar `urllib.parse`: esquema http/https (sin esquema se asume https), host exactamente `docs.google.com`, ruta `/spreadsheets/(u/N/)?d/<id>` con id `[A-Za-z0-9_-]{20,}`. URL resultante: `https://docs.google.com/spreadsheets/d/<id>/edit`, más `?resourcekey=…` si venía (solo `[A-Za-z0-9_-]+`) y `#gid=N` si venía en el fragmento o en la query (solo dígitos). Un `ValueError` de `urlsplit` también acaba en el mensaje para el usuario.
- `validar_lista(form) -> dict` con `sheet_id, url, nombre, responsable, nota, estado`; recorta espacios; máximos: link 2000, nombre 120, responsable 80, nota 500; nombre obligatorio; estado en `ESTADOS`. `ValueError` si algo falla.
- `esta_olvidada(fila, ahora=None) -> bool` (estado pendiente/en_uso y `updated_at` hace más de 7 días; fecha ausente o ilegible → False).
- `filtrar(filas, estado="activas", q="") -> list` (sin acentos ni mayúsculas; todas las palabras de `q` deben aparecer en nombre + responsable + nota).
- `SupabaseListasStore` y `MemoriaListasStore` con `listar()` (por `updated_at` desc, límite 1000), `obtener(id)`, `por_sheet(sheet_id)`, `crear(datos)`, `actualizar(id, datos) -> fila | None` (siempre renueva `updated_at`). Ambos lanzan `ListaDuplicada` si el `sheet_id` ya es de otra fila (en Supabase, código `23505`). Tabla inexistente (`PGRST205`) → `ListasError` que pide ejecutar `supabase_listas_sheets.sql`; los demás fallos → mensaje genérico, sin el texto de la excepción. `obtener_store()`.

**SQL:** `public.listas_sheets`: `id uuid primary key default gen_random_uuid()`, `sheet_id text not null unique`, `url`, `nombre` text not null, `responsable`, `nota` text not null default '', `estado text not null default 'pendiente'` con check, `created_at`, `updated_at timestamptz not null default now()`; índice por `updated_at desc`; RLS activado sin políticas; comentario de cabecera como los demás SQL. Reejecutable.

- [ ] Pruebas primero, cubriendo cada función y el Review Focus (el 23505 con un cliente simulado); verlas fallar; implementar; verlas pasar con `python -m pytest tests/test_listas_sheets.py -q`.

### Task 2: pantalla, navegación y documentación
**Files:** crear `tools/listas_sheets.py`, `templates/listas_sheets.html`, `tests/test_listas_sheets_ruta.py`; modificar `app.py`, `utils/navegacion.py`, `templates/_iconos.html`, `static/app.js`, `README.md`, `tests/test_navegacion_responsive.py` (y otras pruebas que cuenten herramientas).

**Rutas** (blueprint `listas_sheets`; el store se pide con `listas_sheets.obtener_store()` para poder simularlo):
- `GET /listas-sheets` (`index`): args `q`, `estado` (inválido → `activas`), `editar=<id>`.
- `POST /listas-sheets/guardar` (`guardar`): con `id` edita, sin él crea. Bien → flash y redirección al index conservando filtros. Error de validación o duplicado → misma página con 400, mensaje y los valores escritos. El duplicado dice: «Ese Sheet ya está guardado como «NOMBRE» (ESTADO).» Id inexistente → aviso «Esa lista ya no existe.»
- `POST /listas-sheets/estado` (`cambiar_estado`): `id` y `estado` del formulario; flash y redirección conservando filtros. Los filtros viajan como `f_q` y `f_estado` en los POST.
- Id que no sea UUID → se trata como inexistente, sin consultar Supabase.
- `ListasError` → `logger.exception` y aviso en la página, nunca un 500.

**Pantalla** (`encabezado` y `como_funciona` de `_pagina.html`, flashes como en `usuarios_a_sheets_regiones.html`):
1. Tarjeta con formulario en `.grid`: Link, Nombre, Responsable, Estado, Nota. Título «Agregar lista» o «Editar lista» (con «Cancelar»). `maxlength` y `required`. Nota visible: «Esta página es pública: cualquiera con la URL de la consola ve estos links. No pegues listas con teléfonos de clientes que estén abiertas a cualquiera con el enlace.»
2. Tarjeta con filtros GET (`.ic-filtros`) y tabla en `.table-wrap`: Lista (nombre y nota debajo), Responsable, Estado (select + «Guardar», con `aria-label`), Actualizado (hoy / ayer / hace N días en `America/Caracas`, y chip «Olvidada»), Acciones (Abrir con `target="_blank" rel="noopener noreferrer"`, Copiar link, Editar).
3. Vacíos distintos: sin listas todavía / ninguna coincide con el filtro.
4. Sin store: aviso y ni formulario ni tabla.

**Navegación:** entrada al final del grupo Equipo: endpoint `listas_sheets.index`, prefijo `listas_sheets.`, título «Listas en Sheets», icono nuevo `enlace` (eslabón), descripción «Links de los Google Sheets que usa el equipo, con responsable y estado para que no se pierdan.» Conteo de enlaces en la prueba: 17 → 18, y la ruta nueva en esa lista.
**Copiar:** `initCopyButtons()` en `static/app.js` para `[data-copiar]`: `navigator.clipboard.writeText`, texto «Copiado» 2 s con `aria-live`, y `window.prompt` con el link si falla. Subir `app.js` a versión 12 en `ASSET_VERSIONS`. Si hiciera falta CSS, al final de `static/styles.css` y subiendo su versión a 81 (también en las pruebas que la fijan).
**README:** sección breve «Listas en Sheets» con el SQL a ejecutar y el aviso de que es pública.

- [ ] Pruebas de ruta primero (crear, duplicado, editar, cambiar estado, filtros, HTML escapado, sin Supabase, store que falla, id inválido); implementar; `python -m pytest -q` completo.
