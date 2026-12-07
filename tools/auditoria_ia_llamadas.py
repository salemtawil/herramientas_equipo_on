"""Auditoría IA de llamadas: muestra aleatoria del Análisis de llamadas de Multiadmin a Google Sheets."""

import logging
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, Response, current_app, render_template, request

from utils.auditoria_ia_llamadas import (
    CANTIDAD_DEFAULT,
    CANTIDAD_MAX,
    DIAS_MAX,
    ENCABEZADOS,
    FormularioInvalido,
    csv_bytes,
    enviar_a_sheets,
    filas_asignacion,
    filas_coaching,
    filas_criterios,
    generar_muestra,
    nombre_hoja,
    revisores_disponibles,
    validar_formulario,
    webhook_configurado,
)
from utils.errores import mensaje_error_publico
from utils.estado_temporal import cargar_estado_temporal, guardar_estado_temporal
from utils.multiadmin_llamadas import MultiadminLlamadasError
from utils.turnos import cargar_turnos_fijos

auditoria_ia_llamadas_bp = Blueprint("auditoria_ia_llamadas", __name__, url_prefix="/auditoria-ia-llamadas")
logger = logging.getLogger(__name__)

NAMESPACE = "auditoria_ia_llamadas"
SALT = "auditoria-ia-llamadas"
FILAS_VISTA_PREVIA = 60


def _tz_name():
    return os.getenv("CHATWOOT_TIMEZONE", "America/Caracas").strip() or "America/Caracas"


def _revisores():
    try:
        return revisores_disponibles(cargar_turnos_fijos())
    except Exception:  # noqa: BLE001 - sin la lista, el Sheet sigue sirviendo con texto libre
        logger.warning("No se pudo leer la lista de revisores de Turnos de trabajo", exc_info=True)
        return []


def _render(**contexto):
    ayer = (datetime.now(ZoneInfo(_tz_name())) - timedelta(days=1)).date().isoformat()
    formulario = {"desde": ayer, "hasta": ayer, "cantidad": CANTIDAD_DEFAULT, "revisor": ""}
    formulario.update(contexto.pop("formulario", {}))
    return render_template(
        "auditoria_ia_llamadas.html",
        formulario=formulario,
        cantidad_max=CANTIDAD_MAX,
        dias_max=DIAS_MAX,
        encabezados=ENCABEZADOS,
        webhook_configurado=webhook_configurado(),
        revisores=contexto.pop("revisores", None) or _revisores(),
        **contexto,
    )


@auditoria_ia_llamadas_bp.route("", methods=["GET"])
def index():
    return _render()


@auditoria_ia_llamadas_bp.route("/generar", methods=["POST"])
def generar():
    formulario = {campo: (request.form.get(campo) or "").strip() for campo in ("desde", "hasta", "cantidad", "revisor")}
    tz_name = _tz_name()
    try:
        desde_ms, hasta_ms, cantidad = validar_formulario(
            formulario["desde"], formulario["hasta"], formulario["cantidad"], tz_name
        )
        muestra = generar_muestra(desde_ms, hasta_ms, cantidad)
    except (FormularioInvalido, MultiadminLlamadasError) as exc:
        return _render(formulario=formulario, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - se muestra un mensaje seguro y se registra el detalle
        logger.exception("Error al generar la muestra de llamadas")
        return _render(formulario=formulario, error=mensaje_error_publico(exc, "No se pudo generar la muestra"))

    llamadas = muestra["llamadas"]
    resumen = {
        "Llamadas en el rango": muestra["total_rango"],
        "Con conversación": muestra["elegibles"],
        "En la muestra": len(llamadas),
        "Omitidas (sin detalle)": muestra["fallidas"],
    }
    if not llamadas:
        return _render(
            formulario=formulario,
            resumen=resumen,
            error="No hay llamadas con conversación en ese rango que se puedan auditar.",
        )

    filas = filas_criterios(llamadas, formulario["revisor"], tz_name)
    coaching = filas_coaching(llamadas)
    asignacion = filas_asignacion(llamadas, formulario["revisor"], tz_name)
    revisores = _revisores()
    titulo = nombre_hoja(formulario["desde"], formulario["hasta"], formulario["revisor"])
    avisos = []
    if len(llamadas) < cantidad:
        avisos.append(f"Se pidieron {cantidad} llamadas, pero solo se pudieron incluir {len(llamadas)}.")

    spreadsheet_url = ""
    error_sheet = ""
    if webhook_configurado():
        try:
            spreadsheet_url = enviar_a_sheets(titulo, filas, coaching, asignacion, revisores)
        except RuntimeError as exc:
            error_sheet = str(exc)

    estado = guardar_estado_temporal(
        {"titulo": titulo, "filas": filas},
        secret_key=current_app.secret_key,
        salt=SALT,
        namespace=NAMESPACE,
    )
    return _render(
        formulario=formulario,
        resumen=resumen,
        revisores=revisores,
        avisos=avisos,
        titulo=titulo,
        spreadsheet_url=spreadsheet_url,
        error_sheet=error_sheet,
        estado=estado,
        vista_previa=filas[:FILAS_VISTA_PREVIA],
        total_filas=len(filas),
    )


@auditoria_ia_llamadas_bp.route("/descargar", methods=["POST"])
def descargar():
    datos = cargar_estado_temporal(
        request.form.get("estado"), secret_key=current_app.secret_key, salt=SALT, namespace=NAMESPACE
    )
    if not datos:
        return _render(error="La muestra ya no está disponible. Vuelve a generar la muestra para descargar el CSV.")
    return Response(
        csv_bytes(datos["filas"]),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=auditoria_ia_llamadas.csv"},
    )
