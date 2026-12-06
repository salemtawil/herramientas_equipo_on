import logging

from flask import Blueprint, flash, redirect, render_template, request, url_for

from utils.errores import mensaje_error_publico
import utils.turnos_trabajo_store as store


turnos_trabajo_bp = Blueprint("turnos_trabajo", __name__)
logger = logging.getLogger(__name__)


def limpiar_texto(valor):
    return str(valor or "").strip()


def _volver():
    return redirect(url_for("turnos_trabajo.turnos_trabajo"))


def _avisar_error(exc, prefijo):
    """Los errores del store llevan mensajes propios y seguros; el resto se generaliza."""
    if isinstance(exc, store.TurnosTrabajoStorageError):
        flash(f"{prefijo}: {exc}", "warning")
    else:
        flash(mensaje_error_publico(exc, prefijo), "warning")


@turnos_trabajo_bp.route("/turnos-trabajo", methods=["GET"])
def turnos_trabajo():
    estado = store.cargar_estado()
    turnos = store.obtener_turnos_ordenados(estado)
    filas = store.construir_tabla(estado)
    conteos = {turno["id"]: 0 for turno in turnos}
    for fila in filas:
        if fila["active"] and fila["shift_id"] in conteos:
            conteos[fila["shift_id"]] += 1

    return render_template(
        "turnos_trabajo.html",
        filas=filas,
        turnos=turnos,
        conteos=conteos,
        es_v2=store.es_estado_v2(estado),
        last_sync_at=estado.get("last_sync_at", ""),
        sin_turno_id=store.SIN_TURNO_ID,
        history=estado.get("history", [])[:15],
        storage_status=store.obtener_estado_almacenamiento(),
    )


@turnos_trabajo_bp.route("/turnos-trabajo/migracion", methods=["GET"])
def migracion():
    try:
        previa = store.obtener_vista_previa_migracion()
    except Exception as exc:
        logger.exception("Error preparando la vista previa de migración de turnos")
        _avisar_error(exc, "No se pudo preparar la vista previa")
        return _volver()

    if previa is None:
        flash("Los turnos ya usan los agentes de Chatwoot.", "success")
        return _volver()

    return render_template("turnos_trabajo_migracion.html", previa=previa)


@turnos_trabajo_bp.route("/turnos-trabajo/migracion", methods=["POST"])
def confirmar_migracion():
    try:
        resumen = store.confirmar_migracion()
    except Exception as exc:
        logger.exception("Error confirmando la migración de turnos")
        _avisar_error(exc, "No se pudo completar la migración")
        return _volver()

    if resumen.get("ya_migrado"):
        flash("Los turnos ya usan los agentes de Chatwoot.", "success")
    else:
        flash(
            f"Migración completada: {resumen['migrados']} agentes de Chatwoot, "
            f"{resumen['manuales']} manuales y {resumen['descartados']} registros descartados.",
            "success",
        )
    return _volver()


@turnos_trabajo_bp.route("/turnos-trabajo/sincronizar", methods=["POST"])
def sincronizar():
    try:
        resumen = store.sincronizar_con_chatwoot()
        flash(
            f"Sincronizado con Chatwoot: {resumen['nuevos']} nuevos, "
            f"{resumen['actualizados']} actualizados, {resumen['salieron']} ya no están.",
            "success",
        )
    except Exception as exc:
        logger.exception("Error sincronizando turnos con Chatwoot")
        _avisar_error(exc, "No se pudo sincronizar")
    return _volver()


@turnos_trabajo_bp.route("/turnos-trabajo/guardar", methods=["POST"])
def guardar_cambios():
    agent_ids = request.form.getlist("agent_id")
    shift_ids = request.form.getlist("shift_id")
    activos = set(request.form.getlist("activo"))
    originales = request.form.getlist("shift_original")
    activos_originales = set(request.form.getlist("activo_original"))

    if len(originales) == len(agent_ids):
        filas = [
            (agent_id, shift_id, agent_id in activos, original, agent_id in activos_originales)
            for agent_id, shift_id, original in zip(agent_ids, shift_ids, originales)
        ]
    else:
        filas = [(agent_id, shift_id, agent_id in activos) for agent_id, shift_id in zip(agent_ids, shift_ids)]

    try:
        cambios = store.guardar_cambios_agentes(filas)
        flash(f"{cambios} cambios guardados." if cambios else "No había cambios para guardar.", "success")
    except Exception as exc:
        logger.exception("Error guardando cambios de turnos")
        _avisar_error(exc, "No se pudieron guardar los cambios")
    return _volver()


@turnos_trabajo_bp.route("/turnos-trabajo/turnos/<shift_id>/visible", methods=["POST"])
def turno_visible(shift_id):
    visible = request.form.get("visible") == "1"
    try:
        store.set_turno_visible(shift_id, visible)
        flash("Turno visible." if visible else "Turno oculto.", "success")
    except Exception as exc:
        logger.exception("Error cambiando la visibilidad de un turno")
        _avisar_error(exc, "No se pudo actualizar el turno")
    return _volver()


@turnos_trabajo_bp.route("/turnos-trabajo/agentes/<agent_id>/quitar", methods=["POST"])
def quitar_agente(agent_id):
    try:
        store.quitar_agente(agent_id)
        flash("Agente quitado de turnos.", "success")
    except Exception as exc:
        logger.exception("Error quitando agente de turnos")
        _avisar_error(exc, "No se pudo quitar el agente")
    return _volver()


@turnos_trabajo_bp.route("/turnos-trabajo/limpiar-asignaciones", methods=["POST"])
def limpiar_asignaciones():
    confirmacion = limpiar_texto(request.form.get("confirmacion")).upper()
    if confirmacion != "SI":
        flash("Escribe SI para confirmar que quieres mover todos los agentes a Sin turno.", "warning")
        return _volver()

    try:
        cambios = store.limpiar_asignaciones_turnos()
        flash(f"{cambios} agentes fueron movidos a Sin turno.", "success")
    except Exception as exc:
        logger.exception("Error limpiando asignaciones de turnos")
        _avisar_error(exc, "No se pudieron limpiar las asignaciones")
    return _volver()
