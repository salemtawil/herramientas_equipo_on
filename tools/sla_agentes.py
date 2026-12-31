import logging

from flask import Blueprint, render_template, request, send_file

from utils.errores import mensaje_error_publico
from utils.sla_agentes import (
    ESCALA,
    NOTA_MINIMA,
    TODOS,
    TURNOS,
    crear_excel,
    formatear_duracion,
    obtener_sla,
    resolver_rango,
)

sla_agentes_bp = Blueprint("sla_agentes", __name__)
logger = logging.getLogger(__name__)

MIMETYPE_EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@sla_agentes_bp.route("/sla-agentes", methods=["GET", "POST"])
def index():
    advertencia = ""
    resultado = None
    consultado = None
    periodo = request.form.get("periodo", "ayer")
    fecha_inicio = request.form.get("fecha_inicio", "")
    fecha_fin = request.form.get("fecha_fin", "")
    turno = request.form.get("turno", TODOS)

    if request.method == "POST":
        if turno != TODOS and turno not in TURNOS:
            advertencia = "El turno elegido no existe. Elige otro y vuelve a consultar."
        else:
            try:
                rango = resolver_rango(periodo, fecha_inicio, fecha_fin)
                resultado = obtener_sla(rango, turno)
                # Las fechas ya resueltas: la descarga repite exactamente el período consultado.
                consultado = {
                    "fecha_inicio": rango.fecha.isoformat(),
                    "fecha_fin": rango.fin_local[:10],
                    "turno": turno,
                }
                if request.form.get("accion") == "descargar":
                    return send_file(
                        crear_excel(resultado, rango, turno),
                        as_attachment=True,
                        download_name=f"SLA_agentes_{consultado['fecha_inicio']}_{consultado['fecha_fin']}.xlsx",
                        mimetype=MIMETYPE_EXCEL,
                    )
            except Exception as e:
                logger.exception("No se pudo consultar el SLA de agentes")
                resultado = None
                advertencia = mensaje_error_publico(e, "No se pudo consultar el SLA")

    return render_template(
        "sla_agentes.html",
        advertencia=advertencia,
        resultado=resultado,
        consultado=consultado,
        periodo=periodo,
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        turno=turno,
        turnos=TURNOS,
        escala=ESCALA,
        nota_minima=NOTA_MINIMA,
        formatear_duracion=formatear_duracion,
    )
