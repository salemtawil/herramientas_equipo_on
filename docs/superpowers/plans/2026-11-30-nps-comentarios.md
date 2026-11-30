# NPS: comentarios — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Crear una página de comentarios de NPS por sistema y agregar un anexo de comentarios al informe ejecutivo.

**Architecture:**
- Funciones puras nuevas en `utils/nps_comentarios.py`.
- Rutas nuevas en `tools/nps_sistemas.py`.
- Plantilla nueva `templates/nps_comentarios.html`.
- Un anexo en `templates/nps_informe.html`.

**Tech Stack:** Flask, Jinja y pytest. No se agregan dependencias.

**Spec:** `docs/superpowers/specs/2026-11-30-nps-comentarios-design.md`

## Global Constraints

- Paginación de 50 por página.
- Anexo con tope de 150 por sistema, anonimizado y sin nombre ni teléfono.
- Búsqueda sin distinguir mayúsculas ni acentos.
- Semanas de lunes a domingo, en hora de `America/New_York`.

## Review Focus

1. Si se pide una página fuera de rango (p. ej. `pagina=999`) o no numérica, se muestra la última página o la primera, sin error. *(Tarea 1)*
2. Si un comentario solo tiene espacios, no cuenta como comentario. *(Tarea 1)*
3. Si un informe viejo no trae `anexo_comentarios`, la página se ve sin anexo y sin error. *(Tarea 3)*
4. En el CSV, un comentario con comas, comillas o saltos de línea queda bien escapado. *(Tarea 2)*
5. Buscar «cobro» encuentra «Cobró» y «COBRO». *(Tarea 1)*

---

### Task 1: `utils/nps_comentarios.py`

**Produces:**

| Función | Qué devuelve |
|---|---|
| `con_comentario(por_sistema, nombres)` | lista plana de `{sistema, sistema_nombre, puntaje, categoria, comentario, nombre, telefono, creado_ms}`, solo las que tienen texto, de la más reciente a la más antigua |
| `resumen_por_sistema(por_sistema, nombres)` | `[{clave, nombre, respuestas, comentarios, pct, error}]` |
| `filtrar(filas, sistema, semana, categoria, texto)` | la lista filtrada |
| `paginar(filas, pagina, tamano=50)` | `(filas_pagina, pagina_real, total_paginas)` |
| `anexo_informe(por_sistema, desde_ms, hasta_ms, nombres, tope=150)` | `[{clave, nombre, respuestas, comentarios, omitidos, filas: [{puntaje, categoria, texto, fecha}]}]` |

- [ ] Pruebas que cubren los puntos 1, 2 y 5 de Review Focus, el orden por categoría del anexo, el tope con `omitidos` y la anonimización.
- [ ] Implementar.

### Task 2: Página y CSV

- [ ] Agregar las rutas `GET /nps-sistemas/comentarios` y `GET /nps-sistemas/comentarios.csv` (UTF-8 con BOM para Excel).
- [ ] Crear `templates/nps_comentarios.html` y agregar el enlace en `templates/nps_sistemas.html`.
- [ ] Pruebas de ruta (con `listar_todos` simulado):
  - Solo aparecen respuestas con comentario.
  - El filtro por tipo y la búsqueda funcionan.
  - El CSV escapa bien el texto.
  - Si un sistema falla, se avisa solo en él.

### Task 3: Anexo en el informe

- [ ] En `generar_informe`, guardar `datos["anexo_comentarios"] = nps_comentarios.anexo_informe(...)` con el periodo del informe.
- [ ] Agregar en `templates/nps_informe.html` la sección del anexo, con salto de página antes, y su CSS en `static/auditoria_informe.css` (subir la versión del archivo).
- [ ] Pruebas:
  - El informe muestra el anexo sin teléfonos.
  - Un informe sin la llave se muestra igual.
- [ ] Correr `pytest -q` completo, revisar en el navegador y hacer commit cuando el usuario lo pida.
