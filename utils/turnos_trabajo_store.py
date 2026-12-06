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
# Turnos renombrados el 2026-12-05 (los ids internos no cambian) y turnos eliminados.
RENOMBRES_TURNOS = {"Madrugada": "Mañana", "Tarde/Noche": "Tarde", "Media noche": "Noche"}
ORDEN_TURNOS_DIA = ("Mañana", "Tarde", "Noche")
TURNOS_ELIMINADOS = {"Oficina"}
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


def actualizar_turnos(estado):
    """Aplica renombres y eliminaciones de turnos a un estado leído (idempotente)."""
    if not estado or not estado.get("shifts"):
        return estado

    eliminados = {s.get("id") for s in estado["shifts"] if s.get("name") in TURNOS_ELIMINADOS}
    estado["shifts"] = [s for s in estado["shifts"] if s.get("id") not in eliminados]
    for turno in estado["shifts"]:
        turno["name"] = RENOMBRES_TURNOS.get(turno.get("name"), turno.get("name"))

    # Mañana, Tarde y Noche en orden del día, en los mismos puestos que ocupaban.
    del_dia = [t for t in estado["shifts"] if t.get("name") in ORDEN_TURNOS_DIA]
    puestos = sorted(t.get("order", 999) for t in del_dia)
    del_dia.sort(key=lambda t: ORDEN_TURNOS_DIA.index(t["name"]))
    for turno, orden in zip(del_dia, puestos):
        turno["order"] = orden

    assignments = estado.get("assignments", {})
    for agent_id, shift_id in list(assignments.items()):
        if shift_id in eliminados:
            assignments[agent_id] = SIN_TURNO_ID
    return estado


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
        estado = actualizar_turnos(_nuevo_estado_desde_config())
        guardar_estado_archivo(estado)
        return estado

    with open(store_path, "r", encoding="utf-8") as fh:
        return actualizar_turnos(json.load(fh))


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
        return actualizar_turnos(estado)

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
        nombre = nombre_completo(agent)
        if not agent.get("active", True):
            if nombre:
                sin_turno.add(normalizar_texto(nombre))
            continue

        shift_id = assignments.get(agent_id, SIN_TURNO_ID)
        turno_nombre = nombres_turnos.get(shift_id)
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

        agentes = _normalizar_lista_respuesta(ChatwootClient().listar_agentes())
    except Exception as exc:
        raise TurnosTrabajoStorageError("No se pudo leer la lista de agentes de Chatwoot.") from exc
    if not agentes:
        raise TurnosTrabajoStorageError("Chatwoot no devolvió agentes. Revisa la configuración de la cuenta.")
    return agentes


def guardar_respaldo_v1(estado):
    """Copia completa del estado previo a la migración, en Supabase o en archivo."""
    if usar_supabase():
        client = _crear_supabase_client()
        existente = _ejecutar_supabase(
            client.table(SUPABASE_TABLE).select("id").eq("id", SUPABASE_BACKUP_V1_ID).limit(1)
        )
        if getattr(existente, "data", None):
            return  # el primer respaldo es el bueno: nunca se sobrescribe
        _ejecutar_supabase(
            client.table(SUPABASE_TABLE).insert(
                {"id": SUPABASE_BACKUP_V1_ID, "state": estado, "updated_at": _ahora_iso()}
            )
        )
        return

    ruta = os.path.join(os.path.dirname(obtener_store_path()) or ".", BACKUP_V1_FILENAME)
    if os.path.exists(ruta):
        return
    os.makedirs(os.path.dirname(ruta) or ".", exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as fh:
        json.dump(estado, fh, ensure_ascii=False, indent=2)


def _cargar_estado_estricto():
    """Lee el estado real, sin el archivo temporal de respaldo si Supabase falla."""
    if usar_supabase():
        return cargar_estado_supabase()
    return cargar_estado()


def _guardar_estado_estricto(estado):
    """Guarda el estado; si Supabase falla, lanza el error en vez de usar /tmp."""
    if usar_supabase():
        estado["history"] = list(estado.get("history") or [])[:HISTORIAL_MAX]
        guardar_estado_supabase(estado)
        return
    guardar_estado(estado)


def obtener_vista_previa_migracion():
    """Resumen de la migración sin guardar nada. ``None`` si ya es v2."""
    from utils.turnos_migracion import previsualizar_migracion

    estado = _cargar_estado_estricto()
    if es_estado_v2(estado):
        return None
    return previsualizar_migracion(estado, listar_agentes_chatwoot())


def confirmar_migracion():
    from utils.turnos_migracion import previsualizar_migracion

    estado = _cargar_estado_estricto()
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
    _guardar_estado_estricto(nuevo)
    return resumen


def construir_tabla(estado):
    """Filas de la tabla de agentes, ordenadas por nombre."""
    assignments = estado.get("assignments", {})
    filas = []
    for agent_id, agent in estado.get("agents", {}).items():
        filas.append(
            {
                "agent_id": agent_id,
                "name": nombre_completo(agent),
                "email": str(agent.get("email") or ""),
                "role": str(agent.get("role") or ""),
                "shift_id": assignments.get(agent_id, SIN_TURNO_ID),
                "active": bool(agent.get("active", True)),
                "nuevo": bool(agent.get("nuevo", False)),
                "in_chatwoot": bool(agent.get("in_chatwoot", True)),
            }
        )
    return sorted(filas, key=lambda fila: normalizar_texto(fila["name"]))


def sincronizar_con_chatwoot():
    """Trae los agentes de Chatwoot: agrega nuevos y marca a los que salieron."""
    from utils.turnos_migracion import agente_desde_chatwoot

    estado = cargar_estado()
    if not es_estado_v2(estado):
        raise ValueError("Primero confirma la migración a Chatwoot.")

    agentes_cw = [a for a in listar_agentes_chatwoot() if a.get("id") is not None]
    agents = estado.setdefault("agents", {})
    assignments = estado.setdefault("assignments", {})
    vistos = set()
    nuevos = actualizados = 0

    for agente_cw in agentes_cw:
        datos = agente_desde_chatwoot(agente_cw)
        clave = datos["user_id"]
        vistos.add(clave)
        if clave in agents:
            for campo in ("name", "first_name", "last_name", "email", "role"):
                agents[clave][campo] = datos[campo]
            agents[clave]["in_chatwoot"] = True
            agents[clave]["updated_at"] = _ahora_iso()
            actualizados += 1
        else:
            datos["nuevo"] = True
            agents[clave] = datos
            assignments[clave] = SIN_TURNO_ID
            nuevos += 1

    salieron = 0
    for clave, agent in agents.items():
        if agent.get("source") == "chatwoot" and clave not in vistos and agent.get("in_chatwoot", True):
            agent["in_chatwoot"] = False
            agent["updated_at"] = _ahora_iso()
            salieron += 1

    estado["last_sync_at"] = _ahora_iso()
    resumen = {"nuevos": nuevos, "actualizados": actualizados, "salieron": salieron}
    agregar_historial(
        estado,
        "sync_chatwoot",
        f"Sincronizado con Chatwoot: {nuevos} nuevos, {actualizados} actualizados, {salieron} ya no están.",
        after=resumen,
    )
    guardar_estado(estado)
    return resumen


def guardar_cambios_agentes(filas):
    """Aplica ``(agent_id, shift_id, activo[, shift_original, activo_original])``.

    Ignora agentes o turnos inexistentes. Con los valores originales (los que vio
    el formulario), solo aplica los campos que el usuario cambió: así una pestaña
    vieja no revierte lo que otro admin guardó después.
    """
    estado = cargar_estado()
    agents = estado.get("agents", {})
    shifts = {shift["id"] for shift in estado.get("shifts", [])}
    assignments = estado.setdefault("assignments", {})
    cambios = []

    for fila in filas:
        agent_id, shift_id, activo = fila[:3]
        agent_id = str(agent_id or "").strip()
        shift_id = str(shift_id or "").strip()
        if agent_id not in agents or shift_id not in shifts:
            continue

        agent = agents[agent_id]
        antes = assignments.get(agent_id, SIN_TURNO_ID)
        activo = bool(activo)
        if len(fila) >= 5:
            shift_original, activo_original = str(fila[3] or "").strip(), bool(fila[4])
            if shift_id == shift_original:
                shift_id = antes
            if activo == activo_original:
                activo = bool(agent.get("active", True))
        if antes == shift_id and bool(agent.get("active", True)) == activo:
            continue

        assignments[agent_id] = shift_id
        agent["active"] = activo
        if shift_id != SIN_TURNO_ID:
            agent["nuevo"] = False
        agent["updated_at"] = _ahora_iso()
        cambios.append({"agent_id": agent_id, "before": antes, "after": shift_id, "active": activo})

    if cambios:
        agregar_historial(
            estado,
            "bulk_update_agents",
            f"{len(cambios)} agentes actualizados.",
            after=cambios,
        )
        guardar_estado(estado)

    return len(cambios)


def set_turno_visible(shift_id, visible):
    estado = cargar_estado()
    if shift_id == SIN_TURNO_ID:
        raise ValueError("El turno Sin turno no se puede ocultar.")
    turno = next((s for s in estado.get("shifts", []) if s.get("id") == shift_id), None)
    if turno is None:
        raise ValueError("El turno indicado no existe.")

    turno["active"] = bool(visible)
    agregar_historial(
        estado,
        "show_shift" if visible else "hide_shift",
        f"Turno {turno['name']} {'visible' if visible else 'oculto'}.",
        after=bool(visible),
    )
    guardar_estado(estado)


def quitar_agente(agent_id):
    estado = cargar_estado()
    agents = estado.get("agents", {})
    if agent_id not in agents:
        raise ValueError("El agente indicado no existe.")
    if agents[agent_id].get("in_chatwoot", True):
        raise ValueError("Solo se pueden quitar agentes que ya no están en Chatwoot.")

    agente = agents.pop(agent_id)
    estado.setdefault("assignments", {}).pop(agent_id, None)
    agregar_historial(estado, "remove_agent", f"{nombre_completo(agente)} quitado de turnos.", agent_id=agent_id)
    guardar_estado(estado)
