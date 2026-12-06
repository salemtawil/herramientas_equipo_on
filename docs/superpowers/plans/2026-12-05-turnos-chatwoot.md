# Turnos de trabajo con agentes de Chatwoot — Plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que los turnos se configuren sobre la lista real de agentes de Chatwoot (clave = ID de Chatwoot) en una tabla simple, con limpieza única de los datos actuales y sin romper los reportes.

**Architecture:** Se mantiene la fila JSON `work_shift_state`/`main`; el estado pasa a `version: 2`. Un módulo nuevo y puro hace la migración v1→v2 (vista previa + aplicar). El store gana sincronización con Chatwoot y guardado en lote; las rutas Flask y la plantilla se rehacen alrededor de una sola tabla.

**Tech Stack:** Python 3 / Flask / Jinja, `supabase-py`, `ChatwootClient` existente, pytest.

**Spec:** `docs/superpowers/specs/2026-12-05-turnos-chatwoot-design.md`

## Global Constraints

- Server-rendered, sin SPA. Estilos compartidos en `static/styles.css`; JS en `static/turnos_trabajo.js` (sin CSS grande embebido).
- Tablas dentro de `div.table-wrap`. Textos de UI en español.
- Nombres de turno no editables desde la UI (atados a `utils/chatwoot_reportes.py` y `utils/config_ranking.py`).
- `obtener_turnos_configurados()` sigue devolviendo un mapeo `{nombre_turno: [nombres]}` (dict-compatible).
- Clave de agente de Chatwoot: `cw:<id>`. Manuales conservan su clave v1.
- Respaldo antes de migrar: fila `id='main-backup-v1'` (Supabase) o archivo `turnos_trabajo.backup-v1.json` junto al store local.
- Historial recortado a 200 entradas en cada guardado.
- Nunca probar contra producción: los tests ya aíslan store y red (`tests/conftest.py`); Chatwoot se simula parcheando `utils.turnos_trabajo_store.listar_agentes_chatwoot`.
- Commits directos a `main`.

## Review Focus

1. Chatwoot caído o sin credenciales durante vista previa, confirmación o sincronización → aviso en español y el estado guardado no cambia.
2. Confirmar la migración dos veces (doble clic / pestaña vieja) cuando ya es v2 → no hace nada y no sobrescribe el respaldo v1.
3. Agente asignado a un turno oculto → el selector sigue mostrando ese turno (marcado "(oculto)") para no reasignarlo sin querer al guardar.
4. Formulario de guardado viejo con agentes o turnos que ya no existen → se ignoran esas filas, el resto se guarda.
5. Agente renombrado en Chatwoot → al sincronizar cambia el nombre y conserva turno y casilla Reportes.

---

### Task 1: Resolución de turno sin respaldo erróneo + base v2

**Files:**
- Modify: `utils/turnos_trabajo_store.py` (`nombre_completo`, `obtener_turnos_configurados`, `guardar_estado`)
- Modify: `utils/turnos.py` (`obtener_turno`)
- Test: `tests/test_turnos_chatwoot.py` (nuevo)

**Interfaces:**
- Produces:
  - `class ConfigTurnos(dict)` en el store, con atributo `sin_turno: frozenset[str]` (nombres normalizados con `normalizar_texto` de agentes activos conocidos que están en Sin turno o en un turno oculto).
  - `obtener_turnos_configurados(excluir_sin_turno=True) -> ConfigTurnos` (mismo contenido que hoy).
  - `nombre_completo(agent) -> str`: prefiere `agent["name"]`; si no, first+last; si no, `user_id`.
  - `HISTORIAL_MAX = 200`; `guardar_estado` recorta `estado["history"]` a 200 antes de guardar.
  - `obtener_turno(nombre, turnos_config=None)`: tras fallar la coincidencia exacta y la de prefijo, si `normalizar_texto(nombre)` está en `getattr(turnos_config, "sin_turno", frozenset())`, devuelve `"Sin asignar"` sin usar el respaldo por primer nombre.

- [ ] **Step 1: Tests que fallan**

Fixture `estado` en el archivo de tests: escribe un estado con `store.guardar_estado_archivo(...)` (shifts: `madrugada` "Madrugada", `oficina` "Oficina" `active: False`, `sin-turno`) y agentes `cw:1` "Diego B"→madrugada, `cw:2` "Diego Cova"→sin-turno, `cw:3` "Ana Ofi"→oficina.

```python
def test_config_expone_conocidos_sin_turno(estado):
    cfg = store.obtener_turnos_configurados()
    assert cfg["Madrugada"] == ["Diego B"]
    assert "Oficina" not in cfg
    assert {"diego cova", "ana ofi"} <= cfg.sin_turno

def test_conocido_sin_turno_no_hereda_turno_por_primer_nombre(estado):
    cfg = store.obtener_turnos_configurados()
    assert obtener_turno("Diego Cova", cfg) == "Sin asignar"
    assert obtener_turno("Diego B", cfg) == "Madrugada"
    assert obtener_turno("Diego", cfg) == "Madrugada"  # desconocido: respaldo intacto

def test_nombre_completo_prefiere_name():
    assert store.nombre_completo({"name": "Maria Rivas", "first_name": "X"}) == "Maria Rivas"

def test_historial_se_recorta_a_200(estado):
    e = store.cargar_estado(); e["history"] = [{"id": str(i)} for i in range(250)]
    store.guardar_estado(e)
    assert len(store.cargar_estado()["history"]) == 200
```

- [ ] **Step 2:** `python -m pytest tests/test_turnos_chatwoot.py -q` → FAIL (`ConfigTurnos`/`sin_turno` no existe).
- [ ] **Step 3:** Implementar las interfaces de arriba.
- [ ] **Step 4:** `python -m pytest tests/test_turnos_chatwoot.py tests/test_reporte_agentes.py tests/test_auditoria_chats_motor.py -q` → PASS.
- [ ] **Step 5:** Commit `feat: los agentes conocidos sin turno no heredan turno por primer nombre`.

---

### Task 2: Migración v1 → v2 (vista previa, respaldo y aplicar)

**Files:**
- Create: `utils/turnos_migracion.py`
- Modify: `utils/turnos_trabajo_store.py` (lectura de Chatwoot y respaldo)
- Test: `tests/test_turnos_chatwoot.py`

**Interfaces:**
- Produces (store):
  - `listar_agentes_chatwoot() -> list[dict]`: `ChatwootClient().listar_agentes()` pasado por `_normalizar_lista_respuesta` (importar de `utils.chatwoot_reportes`). Errores → `TurnosTrabajoStorageError("No se pudo leer la lista de agentes de Chatwoot.")`.
  - `es_estado_v2(estado) -> bool` (`estado.get("version") == 2`).
  - `guardar_respaldo_v1(estado) -> None`: Supabase upsert `id='main-backup-v1'`, o archivo `turnos_trabajo.backup-v1.json` en el directorio de `obtener_store_path()`.
- Produces (`utils/turnos_migracion.py`, funciones puras sin E/S):
  - `previsualizar_migracion(estado_v1: dict, agentes_cw: list[dict]) -> dict` con claves `estado_nuevo` (dict v2), `migrados` (lista `{nombre, email, turno}`), `manuales` (lista de nombres), `descartados` (int), `sin_turno` (int).
- Produces (store): `confirmar_migracion() -> dict` (el resumen): si ya es v2 → `{"ya_migrado": True}` sin escribir nada; si no, lee Chatwoot, previsualiza, `guardar_respaldo_v1`, agrega historial `migrate_v2` ("Migración a Chatwoot: N migrados, M manuales, K descartados.") y guarda.

Reglas (del spec, exactas): por cada agente de Chatwoot buscar registro v1 por email (insensible a mayúsculas) con turno real; si no hay o el de email está en Sin turno, por `normalizar_texto(name) == normalizar_texto(nombre_completo(v1))` entre registros v1 con turno real de cualquier origen; si nada, Sin turno. `active` del registro elegido, o `True`. Registros usados = "con par". Registros sin par con turno real → `source: "manual"`, `in_chatwoot: False`, conservan clave y turno. Todo lo demás se descarta. Agente v2: `chatwoot_id, name, email, role, in_chatwoot: True, active, source: "chatwoot", nuevo: False, created_at, updated_at` + `first_name/last_name` derivados de `name`. Estado v2: `version: 2`, `shifts` igual, `last_sync_at`, historial conservado.

- [ ] **Step 1: Tests que fallan** (estado v1 de prueba: `a@x.com` "Diego B" en madrugada; `legacy:maria rivas` sin email en madrugada; `report:diego cova` en sin-turno; `legacy:jesus maneiro` en admin; `b@x.com` "Simon" en sin-turno. Chatwoot: `{id:1,name:"Diego B",email:"A@x.com"}`, `{id:2,name:"Maria Rivas",email:"m@x.com"}`, `{id:3,name:"Diego Cova",email:"dc@x.com"}`)

```python
def test_previa_cruza_por_email_y_luego_por_nombre():
    r = previsualizar_migracion(V1, CW)
    a = r["estado_nuevo"]["assignments"]
    assert a["cw:1"] == "madrugada" and a["cw:2"] == "madrugada" and a["cw:3"] == "sin-turno"

def test_previa_conserva_manual_y_descarta_resto():
    r = previsualizar_migracion(V1, CW)
    ag = r["estado_nuevo"]["agents"]
    assert ag["legacy:jesus maneiro"]["source"] == "manual" and ag["legacy:jesus maneiro"]["in_chatwoot"] is False
    assert not any(k.startswith("report:") for k in ag) and "b@x.com" not in ag
    assert r["manuales"] == ["Jesus Maneiro"] and r["estado_nuevo"]["version"] == 2

def test_confirmar_guarda_respaldo_y_es_idempotente(estado_v1, monkeypatch, tmp_path):
    monkeypatch.setattr(store, "listar_agentes_chatwoot", lambda: CW)
    store.confirmar_migracion()
    assert store.es_estado_v2(store.cargar_estado())
    respaldo = Path(store.obtener_store_path()).with_name("turnos_trabajo.backup-v1.json")
    assert json.loads(respaldo.read_text("utf-8")).get("version") != 2
    assert store.confirmar_migracion() == {"ya_migrado": True}
    assert json.loads(respaldo.read_text("utf-8")).get("version") != 2

def test_confirmar_con_chatwoot_caido_no_cambia_nada(estado_v1, monkeypatch):
    def falla(): raise store.TurnosTrabajoStorageError("x")
    monkeypatch.setattr(store, "listar_agentes_chatwoot", falla)
    with pytest.raises(store.TurnosTrabajoStorageError):
        store.confirmar_migracion()
    assert not store.es_estado_v2(store.cargar_estado())
```

- [ ] **Step 2:** Correr → FAIL (módulo no existe).
- [ ] **Step 3:** Implementar.
- [ ] **Step 4:** `python -m pytest tests/test_turnos_chatwoot.py -q` → PASS.
- [ ] **Step 5:** Commit `feat: migración de turnos a agentes de Chatwoot con vista previa y respaldo`.

---

### Task 3: Sincronización, guardado en lote, visibilidad y limpieza del store

**Files:**
- Modify: `utils/turnos_trabajo_store.py`
- Modify: `tools/reporte_agentes.py:21,281` (quitar import y llamada a `registrar_agentes_desde_dataframe`)
- Test: `tests/test_turnos_chatwoot.py`

**Interfaces:**
- Consumes: `listar_agentes_chatwoot`, `es_estado_v2` (Task 2).
- Produces:
  - `sincronizar_con_chatwoot() -> dict` `{"nuevos": int, "actualizados": int, "salieron": int}`. Exige v2 (si no, `ValueError("Primero confirma la migración a Chatwoot.")`). Nuevos: `cw:<id>` en Sin turno con `nuevo: True`, `active: True`. Existentes: actualiza `name/email/role/first_name/last_name`, `in_chatwoot: True`; turno y `active` intactos. Agentes `source: "chatwoot"` ausentes → `in_chatwoot: False`. Pone `last_sync_at`, historial `sync_chatwoot`.
  - `guardar_cambios_agentes(filas: Iterable[tuple[str, str, bool]]) -> int`: por `(agent_id, shift_id, activo)`; ignora agentes o turnos inexistentes; cuenta agentes cuyo turno o `active` cambió; si el turno cambia a uno distinto de Sin turno, `nuevo = False`. Un solo historial `bulk_update_agents` y un solo guardado si hubo cambios.
  - `set_turno_visible(shift_id: str, visible: bool) -> None`: `ValueError` para `sin-turno` o id inexistente; cambia `active` del turno.
  - `quitar_agente(agent_id: str) -> None`: solo si `in_chatwoot` es `False`; si no, `ValueError("Solo se pueden quitar agentes que ya no están en Chatwoot.")`.
  - `construir_tabla(estado) -> list[dict]`: filas `{agent_id, name, email, role, shift_id, active, nuevo, in_chatwoot}` ordenadas por nombre.
- Eliminar: `importar_agents_csv`, `_leer_agents_csv`, `vaciar_agentes`, `registrar_agentes_desde_dataframe`, `mover_agente`, `mover_agentes_masivo`, `set_agente_activo`, `construir_tablero` (y el import de `csv` si queda sin uso).

- [ ] **Step 1: Tests que fallan**

```python
def test_sync_agrega_actualiza_y_marca_salidos(estado_v2, monkeypatch):
    monkeypatch.setattr(store, "listar_agentes_chatwoot",
        lambda: [{"id": 1, "name": "Diego Bravo", "email": "a@x.com", "role": "agent"},
                 {"id": 9, "name": "Nueva", "email": "n@x.com", "role": "agent"}])
    assert store.sincronizar_con_chatwoot() == {"nuevos": 1, "actualizados": 1, "salieron": 1}
    e = store.cargar_estado()
    assert e["agents"]["cw:1"]["name"] == "Diego Bravo" and e["assignments"]["cw:1"] == "madrugada"
    assert e["agents"]["cw:9"]["nuevo"] is True and e["assignments"]["cw:9"] == "sin-turno"
    assert e["agents"]["cw:2"]["in_chatwoot"] is False and e["assignments"]["cw:2"] == "madrugada"

def test_guardar_cambios_ignora_filas_invalidas(estado_v2):
    n = store.guardar_cambios_agentes([("cw:9x", "madrugada", True), ("cw:1", "nope", True),
                                       ("cw:3", "madrugada", False)])
    assert n == 1
    e = store.cargar_estado()
    assert e["assignments"]["cw:3"] == "madrugada" and e["agents"]["cw:3"]["active"] is False

def test_no_se_puede_ocultar_sin_turno(estado_v2):
    with pytest.raises(ValueError):
        store.set_turno_visible("sin-turno", False)

def test_quitar_solo_fuera_de_chatwoot(estado_v2):
    with pytest.raises(ValueError):
        store.quitar_agente("cw:1")
```

Más un test de que `tools.reporte_agentes.construir_contexto_reporte` ya no altera la cantidad de agentes del store.

- [ ] **Step 2:** Correr → FAIL.
- [ ] **Step 3:** Implementar y eliminar las funciones listadas.
- [ ] **Step 4:** `python -m pytest -q` → todo PASS (la suite completa detecta usos de lo eliminado).
- [ ] **Step 5:** Commit `feat: sincroniza turnos con Chatwoot y guarda cambios en lote`.

---

### Task 4: Rutas de la herramienta

**Files:**
- Modify: `tools/turnos_trabajo.py`
- Test: `tests/test_turnos_chatwoot.py`

**Interfaces:**
- Consumes: Tasks 1-3.
- Produces (endpoints, todos redirigen a `turnos_trabajo.turnos_trabajo` con `flash`):
  - `GET /turnos-trabajo` → contexto: `filas` (`construir_tabla`), `turnos` (ordenados, todos), `conteos` (`{shift_id: int}` de agentes activos), `es_v2`, `last_sync_at`, `history[:15]`, `storage_status`.
  - `GET /turnos-trabajo/migracion` (endpoint `migracion`) → página de vista previa (`templates/turnos_trabajo_migracion.html`) con `migrados`, `manuales`, `descartados`, `sin_turno`; si ya es v2 redirige; si Chatwoot falla, flash warning y redirige.
  - `POST /turnos-trabajo/migracion` (endpoint `confirmar_migracion`).
  - `POST /turnos-trabajo/sincronizar` (endpoint `sincronizar`).
  - `POST /turnos-trabajo/guardar` (endpoint `guardar_cambios`): listas paralelas `agent_id`, `shift_id`; `activo` = lista de agent_ids marcados.
  - `POST /turnos-trabajo/turnos/<shift_id>/visible` (endpoint `turno_visible`), campo `visible` "1"/"0".
  - `POST /turnos-trabajo/agentes/<agent_id>/quitar` (endpoint `quitar_agente`).
  - `POST /turnos-trabajo/limpiar-asignaciones`: se mantiene igual.
  - Eliminar: `importar`, `mover-masivo`, `vaciar-agentes`, `mover`, `agentes/<id>/estado`.
- Errores: `mensaje_error_publico(exc, ...)` como hoy; nunca texto crudo de excepción.

- [ ] **Step 1: Tests que fallan** (fixture `cliente` como en `tests/test_endurecimiento_5a.py`)

```python
def test_guardar_desde_formulario(cliente, estado_v2):
    r = cliente.post("/turnos-trabajo/guardar", data={"agent_id": ["cw:3"], "shift_id": ["madrugada"]})
    assert r.status_code == 302
    assert store.cargar_estado()["agents"]["cw:3"]["active"] is False  # casilla no enviada

def test_sincronizar_con_chatwoot_caido_avisa(cliente, estado_v2, monkeypatch):
    def falla(): raise store.TurnosTrabajoStorageError("x")
    monkeypatch.setattr(store, "listar_agentes_chatwoot", falla)
    html = cliente.post("/turnos-trabajo/sincronizar", follow_redirects=True).get_data(as_text=True)
    assert "Chatwoot" in html

def test_pagina_v1_muestra_aviso_de_migracion(cliente, estado_v1):
    assert "Migrar a Chatwoot" in cliente.get("/turnos-trabajo").get_data(as_text=True)

def test_confirmar_migracion_dos_veces(cliente, estado_v1, monkeypatch):
    monkeypatch.setattr(store, "listar_agentes_chatwoot", lambda: CW)
    cliente.post("/turnos-trabajo/migracion"); r = cliente.post("/turnos-trabajo/migracion", follow_redirects=True)
    assert r.status_code == 200 and store.es_estado_v2(store.cargar_estado())
```

- [ ] **Step 2:** Correr → FAIL.
- [ ] **Step 3:** Implementar (las plantillas mínimas para que rendericen se completan en Task 5; aquí basta con que la página contenga los textos testeados).
- [ ] **Step 4:** `python -m pytest -q` → PASS.
- [ ] **Step 5:** Commit `feat: rutas de turnos para migrar, sincronizar y guardar en lote`.

---

### Task 5: Pantalla nueva (tabla, filtros, turnos, vista previa)

**Files:**
- Modify: `templates/turnos_trabajo.html` (reescritura)
- Create: `templates/turnos_trabajo_migracion.html`
- Create: `static/turnos_trabajo.js`
- Modify: `static/styles.css` (bloque `.work-shifts-page`: quitar estilos del tablero en columnas que queden sin uso, agregar los de la tabla)

Contenido exacto (spec, sección Pantalla):
- Cabecera: título, botón "Sincronizar con Chatwoot" (form POST), "Última sincronización: …", total de agentes, almacenamiento. Si `not es_v2`: aviso "Migrar a Chatwoot" con enlace a la vista previa y sin botón de sincronizar.
- Fila de tarjetas por turno visible + "Sin turno" con conteo; clic filtra la tabla por ese turno.
- Buscador + filtros: Todos / Sin turno / Nuevos / Fuera de Chatwoot.
- Un solo `<form>` hacia `guardar_cambios` que envuelve `div.table-wrap > table`: columnas Agente (nombre + email, insignia "Nuevo" o "Fuera de Chatwoot" con botón Quitar como `formaction`), Rol, Turno (`select name=shift_id` + hidden `agent_id`; turnos visibles + el turno actual si está oculto, con "(oculto)"), Reportes (`checkbox name=activo value=agent_id`).
- Barra fija inferior: "N cambios sin guardar" + "Guardar cambios"; filas cambiadas con clase `is-changed`.
- `<details>` "Turnos": cada turno (excepto Sin turno) con botón Mostrar/Ocultar.
- `<details>` "Acciones avanzadas": formulario actual de "Mover todos a Sin turno" (SI).
- `<details>` "Historial".
- Vista previa: tablas de migrados (nombre, email, turno), manuales, conteo de descartados y de sin turno; botón "Confirmar migración" (POST) con `data-confirm`.
- JS (`static/turnos_trabajo.js`): búsqueda, filtros, contador de cambios comparando con `data-original`, aviso `beforeunload` si hay cambios sin guardar.

- [ ] **Step 1:** Implementar plantillas, JS y CSS.
- [ ] **Step 2:** `python -m pytest -q` → PASS.
- [ ] **Step 3:** Verificación manual en navegador con store local (`TURNOS_TRABAJO_STORAGE=local` y `TURNOS_TRABAJO_STORE_PATH` a una copia en el scratchpad, Chatwoot real solo lectura): vista previa → confirmar → cambiar 2 turnos y 1 casilla → Guardar → recargar y ver persistido; ocultar/mostrar un turno; ventana angosta (375px) sin scroll horizontal global; navegación del admin intacta.
- [ ] **Step 4:** Commit `feat: nueva pantalla de turnos con tabla y filtros`.

---

### Task 6: Cierre

- [ ] **Step 1:** Actualizar `README.md` (sección de turnos: fuente Chatwoot, migración, sin import CSV). Sin variables de entorno nuevas.
- [ ] **Step 2:** `python -m pytest -q` → PASS; `python -c "import app"` sin errores.
- [ ] **Step 3:** Commit `docs: turnos de trabajo con Chatwoot` y push a `main`.
- [ ] **Step 4:** La migración en producción la confirma el usuario desde la pantalla (vista previa), no el implementador.
