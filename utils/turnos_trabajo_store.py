import csv
import json
import logging
import os
import uuid
from datetime import datetime

from utils.config_turnos import obtener_turnos_fijos


LOCAL_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
STORE_FILENAME = "turnos_trabajo.json"
SUPABASE_TABLE = "work_shift_state"
SUPABASE_STATE_ID = "main"
SIN_TURNO_ID = "sin-turno"
SIN_TURNO_LABEL = "Sin turno"
HISTORIAL_MAX = 200
_STORAGE_WARNING = ""
logger = logging.getLogger(__name__)


class TurnosTrabajoStorageError(Exception):
    pass


class ConfigTurnos(dict):
    """``{nombre_turno: [nombres]}`` con los nombres de agentes conocidos sin turno.

    ``sin_turno`` guarda (normalizados) los agentes activos que están en Sin turno
    o en un turno oculto: así ``obtener_turno`` no les adjudica el turno de otra
    persona con el mismo primer nombre.
    """

    def __init__(self, *args, sin_turno=frozenset(), **kwargs):
        super().__init__(*args, **kwargs)
        self.sin_turno = frozenset(sin_turno)


def obtener_store_path():
    configured_path = str(os.getenv("TURNOS_TRABAJO_STORE_PATH") or "").strip()
    if configured_path:
        return configured_path

    if os.getenv("VERCEL") or os.getenv("VERCEL_ENV"):
        return os.path.join("/tmp", STORE_FILENAME)

    return os.path.join(LOCAL_DATA_DIR, STORE_FILENAME)


def usar_supabase():
    storage_mode = str(os.getenv("TURNOS_TRABAJO_STORAGE") or "").strip().lower()
    if storage_mode == "local":
        return False
    if storage_mode == "supabase":
        return True
    return bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_ROLE_KEY"))


def en_entorno_serverless():
    """True en Vercel, donde el disco local es temporal y propio de cada instancia."""
    return bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))


def obtener_estado_almacenamiento():
    """Modo de almacenamiento para mostrar en la interfaz.

    Nunca incluye URLs, claves ni el texto de excepciones: solo mensajes propios.
    Modos: ``supabase`` (compartido), ``fallback`` (Supabase falló y se usa un
    archivo temporal), ``temporal`` (servidor sin Supabase: archivo efímero) y
    ``local`` (archivo del equipo en desarrollo).
    """
    if usar_supabase():
        if _STORAGE_WARNING:
            return {
                "mode": "fallback",
                "label": "Almacenamiento temporal",
                "detail": "Supabase no respondió. Los cambios de turnos se están guardando en un "
                "archivo temporal de este servidor y pueden perderse.",
                "persistente": False,
            }
        return {
            "mode": "supabase",
            "label": "Compartido",
            "detail": "Los cambios se guardan en Supabase y son visibles para otros admins.",
            "persistente": True,
        }

    if en_entorno_serverless():
        return {
            "mode": "temporal",
            "label": "Almacenamiento temporal",
            "detail": "Supabase no está configurado. Los cambios de turnos se guardan en un archivo "
            "temporal de esta instancia y se perderán cuando se recicle.",
            "persistente": False,
        }

    return {
        "mode": "local",
        "label": "Local",
        "detail": "Los cambios se guardan en el archivo local de este equipo.",
        "persistente": True,
    }


def registrar_modo_almacenamiento():
    """Deja en el log el modo activo, sin rutas, URLs ni claves."""
    estado = obtener_estado_almacenamiento()
    nivel = logging.INFO if estado["persistente"] else logging.WARNING
    logger.log(nivel, "Almacenamiento de turnos: modo=%s persistente=%s", estado["mode"], estado["persistente"])
    return estado


def _registrar_fallo_supabase(exc, operacion):
    global _STORAGE_WARNING
    _STORAGE_WARNING = str(exc)
    causa = type(exc.__cause__).__name__ if exc.__cause__ else type(exc).__name__
    logger.warning(
        "Almacenamiento de turnos: Supabase falló al %s (%s); se usa un archivo temporal.",
        operacion,
        causa,
    )


def _crear_supabase_client():
    try:
        from supabase import create_client
    except ImportError as exc:
        raise TurnosTrabajoStorageError(
            "La dependencia 'supabase' no está instalada en el entorno."
        ) from exc

    url = str(os.getenv("SUPABASE_URL") or "").strip()
    service_role_key = str(os.getenv("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url:
        raise TurnosTrabajoStorageError("No está configurada la variable SUPABASE_URL.")
    if not service_role_key:
        raise TurnosTrabajoStorageError("No está configurada la variable SUPABASE_SERVICE_ROLE_KEY.")

    return create_client(url, service_role_key)


def _normalizar_estado_supabase(registro):
    estado = registro.get("state") if registro else None
    if isinstance(estado, str):
        return json.loads(estado)
    if isinstance(estado, dict):
        return estado
    return None


def _ejecutar_supabase(query):
    try:
        return query.execute()
    except Exception as exc:
        raise TurnosTrabajoStorageError(
            "No se pudo leer o guardar turnos en Supabase. "
            f"Verifica que exista la tabla {SUPABASE_TABLE}."
        ) from exc


def _ahora_iso():
    return datetime.now().replace(microsecond=0).isoformat()


def normalizar_texto(valor):
    return " ".join(str(valor or "").strip().lower().split())


def limpiar_campo(valor):
    if valor is None:
        return ""
    try:
        if valor != valor:
            return ""
    except Exception:
        pass
    return str(valor).strip()


def nombre_completo(agent):
    nombre_chatwoot = str(agent.get("name") or "").strip()
    if nombre_chatwoot:
        return nombre_chatwoot
    nombre = str(agent.get("first_name") or "").strip()
    apellido = str(agent.get("last_name") or "").strip()
    return f"{nombre} {apellido}".strip() or str(agent.get("user_id") or "").strip()


def _slug_turno(nombre):
    base = normalizar_texto(nombre).replace("/", "-").replace(" ", "-")
    return base or f"turno-{uuid.uuid4().hex[:8]}"


def _agent_id_from_name(nombre):
    return f"legacy:{normalizar_texto(nombre)}"


def _nuevo_estado_desde_config():
    turnos = []
    agents = {}
    assignments = {}

    for orden, (nombre_turno, nombres_agentes) in enumerate(obtener_turnos_fijos().items()):
        shift_id = _slug_turno(nombre_turno)
        turnos.append(
            {
                "id": shift_id,
                "name": nombre_turno,
                "order": orden,
                "active": True,
            }
        )

        for nombre in nombres_agentes:
            nombre_limpio = str(nombre or "").strip()
            if not nombre_limpio:
                continue

            agent_id = _agent_id_from_name(nombre_limpio)
            if agent_id not in agents:
                partes = nombre_limpio.split(" ", 1)
                agents[agent_id] = {
                    "user_id": agent_id,
                    "email": "",
                    "first_name": partes[0],
                    "last_name": partes[1] if len(partes) > 1 else "",
                    "role_name": "",
                    "system_name": "",
                    "department_ids": "",
                    "active": True,
                    "source": "config",
                    "created_at": _ahora_iso(),
                    "updated_at": _ahora_iso(),
                }
            assignments[agent_id] = shift_id

    turnos.append(
        {
            "id": SIN_TURNO_ID,
            "name": SIN_TURNO_LABEL,
            "order": len(turnos),
            "active": True,
        }
    )

    return {
        "version": 1,
        "created_at": _ahora_iso(),
        "updated_at": _ahora_iso(),
        "shifts": turnos,
        "agents": agents,
        "assignments": assignments,
        "history": [
            {
                "id": uuid.uuid4().hex,
                "at": _ahora_iso(),
                "action": "bootstrap",
                "detail": "Estado inicial generado desde utils/config_turnos.py",
            }
        ],
    }


def cargar_estado():
    if usar_supabase():
        try:
            estado = cargar_estado_supabase()
            global _STORAGE_WARNING
            _STORAGE_WARNING = ""
            return estado
        except TurnosTrabajoStorageError as exc:
            _registrar_fallo_supabase(exc, "leer")

    return cargar_estado_archivo()


def cargar_estado_archivo():

    store_path = obtener_store_path()
    if not os.path.exists(store_path):
        estado = _nuevo_estado_desde_config()
        guardar_estado_archivo(estado)
        return estado

    with open(store_path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def guardar_estado(estado):
    estado["history"] = list(estado.get("history") or [])[:HISTORIAL_MAX]
    if usar_supabase():
        try:
            guardar_estado_supabase(estado)
            global _STORAGE_WARNING
            _STORAGE_WARNING = ""
            return
        except TurnosTrabajoStorageError as exc:
            _registrar_fallo_supabase(exc, "guardar")

    guardar_estado_archivo(estado)


def guardar_estado_archivo(estado):
    store_path = obtener_store_path()
    os.makedirs(os.path.dirname(store_path), exist_ok=True)
    estado["updated_at"] = _ahora_iso()
    with open(store_path, "w", encoding="utf-8") as fh:
        json.dump(estado, fh, ensure_ascii=False, indent=2)


def cargar_estado_supabase():
    client = _crear_supabase_client()
    response = _ejecutar_supabase(
        client.table(SUPABASE_TABLE)
        .select("state")
        .eq("id", SUPABASE_STATE_ID)
        .limit(1)
    )
    data = getattr(response, "data", None) or []
    estado = _normalizar_estado_supabase(data[0]) if data else None
    if estado and estado.get("shifts"):
        return estado

    estado = cargar_estado_archivo()
    guardar_estado_supabase(estado, client=client)
    return estado


def guardar_estado_supabase(estado, client=None):
    if client is None:
        client = _crear_supabase_client()

    estado["updated_at"] = _ahora_iso()
    payload = {
        "id": SUPABASE_STATE_ID,
        "state": estado,
        "updated_at": estado["updated_at"],
    }
    _ejecutar_supabase(client.table(SUPABASE_TABLE).upsert(payload))


def agregar_historial(estado, action, detail, agent_id=None, before=None, after=None):
    estado.setdefault("history", []).insert(
        0,
        {
            "id": uuid.uuid4().hex,
            "at": _ahora_iso(),
            "action": action,
            "detail": detail,
            "agent_id": agent_id,
            "before": before,
            "after": after,
        },
    )


def obtener_turnos_ordenados(estado):
    return sorted(estado.get("shifts", []), key=lambda item: (item.get("order", 999), item.get("name", "")))


def obtener_agentes_ordenados(estado):
    agents = list(estado.get("agents", {}).values())
    return sorted(agents, key=lambda item: normalizar_texto(nombre_completo(item)))


def construir_tablero(estado):
    turnos = obtener_turnos_ordenados(estado)
    agents = estado.get("agents", {})
    assignments = estado.get("assignments", {})
    tablero = []

    for turno in turnos:
        filas = []
        for agent_id, agent in agents.items():
            if assignments.get(agent_id, SIN_TURNO_ID) == turno["id"]:
                filas.append({**agent, "display_name": nombre_completo(agent)})

        tablero.append(
            {
                **turno,
                "agents": sorted(filas, key=lambda item: normalizar_texto(item["display_name"])),
            }
        )

    return tablero


def obtener_turnos_configurados(excluir_sin_turno=True):
    estado = cargar_estado()
    turnos = obtener_turnos_ordenados(estado)
    agents = estado.get("agents", {})
    assignments = estado.get("assignments", {})
    config = {}
    sin_turno = set()

    for turno in turnos:
        shift_id = turno.get("id")
        if excluir_sin_turno and shift_id == SIN_TURNO_ID:
            continue
        if not turno.get("active", True):
            continue
        config[turno["name"]] = []

    nombres_turnos = {
        turno.get("id"): turno.get("name")
        for turno in turnos
        if turno.get("name") in config
    }

    for agent_id, agent in agents.items():
        if not agent.get("active", True):
            continue

        shift_id = assignments.get(agent_id, SIN_TURNO_ID)
        turno_nombre = nombres_turnos.get(shift_id)
        nombre = nombre_completo(agent)
        if not turno_nombre:
            if nombre:
                sin_turno.add(normalizar_texto(nombre))
            continue

        if nombre:
            config[turno_nombre].append(nombre)

    for turno, nombres in config.items():
        config[turno] = sorted(set(nombres), key=normalizar_texto)

    asignados = {normalizar_texto(n) for nombres in config.values() for n in nombres}
    return ConfigTurnos(config, sin_turno=sin_turno - asignados)


def mover_agente(agent_id, shift_id):
    estado = cargar_estado()
    agents = estado.get("agents", {})
    shifts = {shift["id"]: shift for shift in estado.get("shifts", [])}

    if agent_id not in agents:
        raise ValueError("El agente indicado no existe.")
    if shift_id not in shifts:
        raise ValueError("El turno indicado no existe.")

    antes = estado.setdefault("assignments", {}).get(agent_id, SIN_TURNO_ID)
    estado["assignments"][agent_id] = shift_id

    agents[agent_id]["active"] = True
    agents[agent_id]["updated_at"] = _ahora_iso()
    agregar_historial(
        estado,
        "move_agent",
        f"{nombre_completo(agents[agent_id])} movido a {shifts[shift_id]['name']}.",
        agent_id=agent_id,
        before=antes,
        after=shift_id,
    )
    guardar_estado(estado)


def mover_agentes_masivo(movimientos):
    estado = cargar_estado()
    agents = estado.get("agents", {})
    shifts = {shift["id"]: shift for shift in estado.get("shifts", [])}
    assignments = estado.setdefault("assignments", {})
    cambios = []

    for agent_id, shift_id in movimientos:
        agent_id = str(agent_id or "").strip()
        shift_id = str(shift_id or "").strip()

        if not agent_id or not shift_id:
            continue
        if agent_id not in agents or shift_id not in shifts:
            continue

        antes = assignments.get(agent_id, SIN_TURNO_ID)
        if antes == shift_id:
            continue

        assignments[agent_id] = shift_id
        agents[agent_id]["active"] = True
        agents[agent_id]["updated_at"] = _ahora_iso()
        cambios.append(
            {
                "agent_id": agent_id,
                "before": antes,
                "after": shift_id,
            }
        )

    if cambios:
        agregar_historial(
            estado,
            "bulk_move_agents",
            f"{len(cambios)} agentes movidos en lote.",
            before=[item["before"] for item in cambios],
            after=[item["after"] for item in cambios],
        )
        guardar_estado(estado)

    return len(cambios)


def limpiar_asignaciones_turnos():
    estado = cargar_estado()
    agents = estado.get("agents", {})
    assignments = estado.setdefault("assignments", {})
    cambios = 0
    antes = {}

    for agent_id in agents.keys():
        turno_actual = assignments.get(agent_id, SIN_TURNO_ID)
        if turno_actual != SIN_TURNO_ID:
            antes[agent_id] = turno_actual
            assignments[agent_id] = SIN_TURNO_ID
            agents[agent_id]["updated_at"] = _ahora_iso()
            cambios += 1

    if cambios:
        agregar_historial(
            estado,
            "clear_assignments",
            f"{cambios} agentes movidos a {SIN_TURNO_LABEL}.",
            before=antes,
            after=SIN_TURNO_ID,
        )
        guardar_estado(estado)

    return cambios


def vaciar_agentes():
    estado = cargar_estado()
    total_agentes = len(estado.get("agents", {}))
    total_asignaciones = len(estado.get("assignments", {}))

    estado["agents"] = {}
    estado["assignments"] = {}

    agregar_historial(
        estado,
        "clear_agents",
        f"Lista limpiada: {total_agentes} agentes eliminados de turnos.",
        before={"agents": total_agentes, "assignments": total_asignaciones},
        after={"agents": 0, "assignments": 0},
    )
    guardar_estado(estado)

    return total_agentes


def registrar_agentes_desde_dataframe(df):
    estado = cargar_estado()
    agents = estado.setdefault("agents", {})
    assignments = estado.setdefault("assignments", {})
    nuevos = []
    actualizados = []

    for _, fila in df.iterrows():
        first_name = limpiar_campo(fila.get("First Name"))
        last_name = limpiar_campo(fila.get("Last Name"))
        display_name = f"{first_name} {last_name}".strip()
        if not display_name:
            continue

        user_id = limpiar_campo(fila.get("User ID"))
        if not user_id:
            user_id = f"report:{normalizar_texto(display_name)}"

        payload = {
            "user_id": user_id,
            "email": limpiar_campo(fila.get("Email")),
            "first_name": first_name,
            "last_name": last_name,
            "role_name": limpiar_campo(fila.get("Role Name")),
            "system_name": limpiar_campo(fila.get("System Name")),
            "department_ids": limpiar_campo(fila.get("Department IDs")),
            "source": "report_csv",
            "updated_at": _ahora_iso(),
        }

        if user_id in agents:
            estaba_activo = agents[user_id].get("active", True)
            agents[user_id].update(payload)
            agents[user_id]["active"] = estaba_activo
            actualizados.append(user_id)
            continue

        legacy_id = _agent_id_from_name(display_name)
        if legacy_id in agents:
            anterior = agents.pop(legacy_id)
            payload["created_at"] = anterior.get("created_at") or _ahora_iso()
            payload["active"] = anterior.get("active", True)
            agents[user_id] = payload
            assignments[user_id] = assignments.pop(legacy_id, SIN_TURNO_ID)
            actualizados.append(user_id)
            continue

        payload["created_at"] = _ahora_iso()
        payload["active"] = True
        agents[user_id] = payload
        assignments[user_id] = SIN_TURNO_ID
        nuevos.append(user_id)

    if nuevos or actualizados:
        agregar_historial(
            estado,
            "sync_report_csv",
            f"CSV de reporte sincronizado: {len(nuevos)} nuevos, {len(actualizados)} actualizados.",
            after={"new": len(nuevos), "updated": len(actualizados)},
        )
        guardar_estado(estado)

    return {"nuevos": len(nuevos), "actualizados": len(actualizados)}


def set_agente_activo(agent_id, active):
    estado = cargar_estado()
    agents = estado.get("agents", {})
    if agent_id not in agents:
        raise ValueError("El agente indicado no existe.")

    agents[agent_id]["active"] = bool(active)
    agents[agent_id]["updated_at"] = _ahora_iso()
    agregar_historial(
        estado,
        "activate_agent" if active else "deactivate_agent",
        f"{nombre_completo(agents[agent_id])} {'reactivado' if active else 'desactivado'}.",
        agent_id=agent_id,
        after=bool(active),
    )
    guardar_estado(estado)


def _leer_agents_csv(file_storage):
    contenido = file_storage.read()
    if hasattr(file_storage, "seek"):
        file_storage.seek(0)

    texto = contenido.decode("utf-8-sig")
    return list(csv.DictReader(texto.splitlines()))


def importar_agents_csv(file_storage):
    filas = _leer_agents_csv(file_storage)
    estado = cargar_estado()
    agents = estado.setdefault("agents", {})
    assignments = estado.setdefault("assignments", {})

    nuevos = []
    actualizados = []
    vinculados = []
    sin_user_id = []

    def nombre_desde_fila(fila):
        return f"{str(fila.get('First Name') or '').strip()} {str(fila.get('Last Name') or '').strip()}".strip()

    def construir_indice_legacy():
        por_nombre = {}
        por_primer_nombre = {}
        for agent_id, agent in agents.items():
            if not str(agent_id).startswith("legacy:"):
                continue

            display_name = nombre_completo(agent)
            nombre_norm = normalizar_texto(display_name)
            primer_nombre = normalizar_texto(display_name.split(" ", 1)[0])
            if nombre_norm:
                por_nombre[nombre_norm] = agent_id
            if primer_nombre:
                por_primer_nombre.setdefault(primer_nombre, agent_id)
        return por_nombre, por_primer_nombre

    for fila in filas:
        user_id = str(fila.get("User ID") or "").strip()
        if not user_id:
            sin_user_id.append(fila)
            continue

        payload = {
            "user_id": user_id,
            "email": str(fila.get("Email") or "").strip(),
            "first_name": str(fila.get("First Name") or "").strip(),
            "last_name": str(fila.get("Last Name") or "").strip(),
            "role_name": str(fila.get("Role Name") or "").strip(),
            "system_name": str(fila.get("System Name") or "").strip(),
            "department_ids": str(fila.get("Department IDs") or "").strip(),
            "active": True,
            "source": "agents_csv",
            "updated_at": _ahora_iso(),
        }

        if user_id in agents:
            agents[user_id].update(payload)
            actualizados.append(user_id)
        else:
            por_nombre, por_primer_nombre = construir_indice_legacy()
            nombre_norm = normalizar_texto(nombre_desde_fila(fila))
            primer_nombre = normalizar_texto(str(fila.get("First Name") or "").strip())
            legacy_id = por_nombre.get(nombre_norm) or por_primer_nombre.get(primer_nombre)

            if legacy_id and legacy_id in agents:
                anterior = agents.pop(legacy_id)
                payload["created_at"] = anterior.get("created_at") or _ahora_iso()
                agents[user_id] = payload
                assignments[user_id] = assignments.pop(legacy_id, SIN_TURNO_ID)
                vinculados.append(user_id)
            else:
                payload["created_at"] = _ahora_iso()
                agents[user_id] = payload
                assignments[user_id] = SIN_TURNO_ID
                nuevos.append(user_id)

    agregar_historial(
        estado,
        "import_agents_csv",
        (
            f"CSV importado: {len(nuevos)} nuevos, {len(vinculados)} vinculados, "
            f"{len(actualizados)} actualizados, {len(sin_user_id)} sin User ID."
        ),
        after={
            "new": len(nuevos),
            "linked": len(vinculados),
            "updated": len(actualizados),
            "missing_user_id": len(sin_user_id),
        },
    )
    guardar_estado(estado)

    return {
        "filas": len(filas),
        "nuevos": len(nuevos),
        "vinculados": len(vinculados),
        "actualizados": len(actualizados),
        "sin_user_id": len(sin_user_id),
    }


# ---------------------------------------------------------------------------
# Chatwoot y migración a la versión 2
# ---------------------------------------------------------------------------

SUPABASE_BACKUP_V1_ID = "main-backup-v1"
BACKUP_V1_FILENAME = "turnos_trabajo.backup-v1.json"


def es_estado_v2(estado):
    return (estado or {}).get("version") == 2


def listar_agentes_chatwoot():
    """Agentes de la cuenta de Chatwoot (solo lectura)."""
    try:
        from utils.chatwoot_reportes import ChatwootClient, _normalizar_lista_respuesta

        return _normalizar_lista_respuesta(ChatwootClient().listar_agentes())
    except Exception as exc:
        raise TurnosTrabajoStorageError("No se pudo leer la lista de agentes de Chatwoot.") from exc


def guardar_respaldo_v1(estado):
    """Copia completa del estado previo a la migración, en Supabase o en archivo."""
    if usar_supabase():
        client = _crear_supabase_client()
        _ejecutar_supabase(
            client.table(SUPABASE_TABLE).upsert(
                {"id": SUPABASE_BACKUP_V1_ID, "state": estado, "updated_at": _ahora_iso()}
            )
        )
        return

    ruta = os.path.join(os.path.dirname(obtener_store_path()) or ".", BACKUP_V1_FILENAME)
    os.makedirs(os.path.dirname(ruta) or ".", exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as fh:
        json.dump(estado, fh, ensure_ascii=False, indent=2)


def obtener_vista_previa_migracion():
    """Resumen de la migración sin guardar nada. ``None`` si ya es v2."""
    from utils.turnos_migracion import previsualizar_migracion

    estado = cargar_estado()
    if es_estado_v2(estado):
        return None
    return previsualizar_migracion(estado, listar_agentes_chatwoot())


def confirmar_migracion():
    from utils.turnos_migracion import previsualizar_migracion

    estado = cargar_estado()
    if es_estado_v2(estado):
        return {"ya_migrado": True}

    resultado = previsualizar_migracion(estado, listar_agentes_chatwoot())
    guardar_respaldo_v1(estado)
    nuevo = resultado["estado_nuevo"]
    resumen = {
        "migrados": len(resultado["migrados"]),
        "manuales": len(resultado["manuales"]),
        "descartados": resultado["descartados"],
    }
    agregar_historial(
        nuevo,
        "migrate_v2",
        f"Migración a Chatwoot: {resumen['migrados']} migrados, {resumen['manuales']} manuales, "
        f"{resumen['descartados']} descartados.",
        after=resumen,
    )
    guardar_estado(nuevo)
    return resumen
