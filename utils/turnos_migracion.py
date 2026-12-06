"""Migración única del estado de turnos v1 a v2 (agentes de Chatwoot).

Funciones puras: no leen ni guardan nada. ``utils.turnos_trabajo_store`` se
encarga de traer los agentes de Chatwoot, respaldar y guardar.
"""

from datetime import datetime

SIN_TURNO_ID = "sin-turno"


def _ahora_iso():
    return datetime.now().replace(microsecond=0).isoformat()


def _normalizar(valor):
    return " ".join(str(valor or "").strip().lower().split())


def _nombre_v1(agent):
    nombre = str(agent.get("name") or "").strip()
    if nombre:
        return nombre
    return f"{str(agent.get('first_name') or '').strip()} {str(agent.get('last_name') or '').strip()}".strip()


def agente_desde_chatwoot(agente_cw, active=True, created_at=None):
    """Registro v2 de un agente de Chatwoot (clave ``cw:<id>``)."""
    nombre = str(agente_cw.get("name") or agente_cw.get("available_name") or "").strip()
    if not nombre:
        nombre = str(agente_cw.get("email") or f"Agente {agente_cw.get('id')}").strip()
    partes = nombre.split(" ", 1)
    ahora = _ahora_iso()
    return {
        "user_id": f"cw:{agente_cw['id']}",
        "chatwoot_id": int(agente_cw["id"]),
        "name": nombre,
        "first_name": partes[0],
        "last_name": partes[1] if len(partes) > 1 else "",
        "email": str(agente_cw.get("email") or "").strip(),
        "role": str(agente_cw.get("role") or "").strip(),
        "in_chatwoot": True,
        "active": bool(active),
        "nuevo": False,
        "source": "chatwoot",
        "created_at": created_at or ahora,
        "updated_at": ahora,
    }


def previsualizar_migracion(estado_v1, agentes_cw):
    """Calcula el estado v2 y un resumen, sin guardar nada.

    Para cada agente de Chatwoot se busca su registro v1: primero por email (si
    ese registro tiene turno real); si no, por nombre exacto normalizado entre
    registros v1 con turno real. Los registros v1 sin par que tienen turno real
    se conservan como manuales; el resto se descarta.
    """
    agents_v1 = estado_v1.get("agents", {}) or {}
    assignments_v1 = estado_v1.get("assignments", {}) or {}
    shifts = [dict(s) for s in estado_v1.get("shifts", [])]
    turnos_validos = {s.get("id") for s in shifts}
    nombres_turno = {s.get("id"): s.get("name") for s in shifts}

    def turno_de(agent_id):
        turno = assignments_v1.get(agent_id, SIN_TURNO_ID)
        return turno if turno in turnos_validos else SIN_TURNO_ID

    con_turno = {aid for aid in agents_v1 if turno_de(aid) != SIN_TURNO_ID}
    por_email = {}
    por_nombre = {}
    for agent_id, agent in agents_v1.items():
        email = _normalizar(agent.get("email"))
        if email:
            por_email.setdefault(email, agent_id)
        if agent_id in con_turno:
            nombre = _normalizar(_nombre_v1(agent))
            if nombre:
                por_nombre.setdefault(nombre, agent_id)

    usados = set()
    agents = {}
    assignments = {}
    migrados = []

    for agente_cw in agentes_cw or []:
        if agente_cw.get("id") is None:
            continue
        nuevo = agente_desde_chatwoot(agente_cw)
        elegido = por_email.get(_normalizar(nuevo["email"])) if nuevo["email"] else None
        if elegido not in con_turno:
            candidato = por_nombre.get(_normalizar(nuevo["name"]))
            elegido = candidato if candidato and candidato not in usados else elegido
        if elegido:
            usados.add(elegido)
            anterior = agents_v1[elegido]
            nuevo["active"] = bool(anterior.get("active", True))
            nuevo["created_at"] = anterior.get("created_at") or nuevo["created_at"]
        turno = turno_de(elegido) if elegido else SIN_TURNO_ID
        agents[nuevo["user_id"]] = nuevo
        assignments[nuevo["user_id"]] = turno
        migrados.append({"nombre": nuevo["name"], "email": nuevo["email"], "turno": nombres_turno.get(turno, turno)})

    manuales = []
    descartados = 0
    for agent_id, agent in agents_v1.items():
        if agent_id in usados:
            continue
        if agent_id in con_turno:
            manual = dict(agent)
            manual.update({
                "name": _nombre_v1(agent),
                "source": "manual",
                "in_chatwoot": False,
                "nuevo": False,
                "updated_at": _ahora_iso(),
            })
            agents[agent_id] = manual
            assignments[agent_id] = turno_de(agent_id)
            manuales.append(manual["name"])
        else:
            descartados += 1

    estado_nuevo = {
        "version": 2,
        "created_at": estado_v1.get("created_at") or _ahora_iso(),
        "updated_at": _ahora_iso(),
        "last_sync_at": _ahora_iso(),
        "shifts": shifts,
        "agents": agents,
        "assignments": assignments,
        "history": list(estado_v1.get("history") or []),
    }
    return {
        "estado_nuevo": estado_nuevo,
        "migrados": sorted(migrados, key=lambda item: _normalizar(item["nombre"])),
        "manuales": sorted(manuales, key=_normalizar),
        "descartados": descartados,
        "sin_turno": sum(1 for t in assignments.values() if t == SIN_TURNO_ID),
    }
