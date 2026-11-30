"""NPS por sistema: NPS semanal de cada sistema del multiadmin y seguimiento de detractores."""

import logging
from datetime import date, datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for

from utils import multiadmin_nps, nps_calculo
from utils.nps_seguimiento_store import ESTADOS, MemoriaNpsStore, NpsConfigError, NpsError, obtener_store

nps_sistemas_bp = Blueprint("nps_sistemas", __name__)
logger = logging.getLogger(__name__)

OPCIONES_SEMANAS = (4, 8, 12)
SEMANAS_DEFECTO = 8
FILTROS_ESTADO = {"pendiente": "Pendientes", "contactado": "Contactados", "resuelto": "Resueltos", "todos": "Todos"}
MAX_NOTA = 500
MAX_POR = 80
COOKIE_POR = "nps_por"
DIAS_COOKIE_POR = 180

# Modo prueba: el seguimiento vive solo en la memoria del proceso; nunca toca Supabase.
STORE_PRUEBA = MemoriaNpsStore()


def _store(prueba):
    if prueba:
        return STORE_PRUEBA, ""
    try:
        return obtener_store(), ""
    except NpsConfigError as exc:
        return None, str(exc)


def _filtros(fuente):
    try:
        semanas = int(fuente.get("semanas") or SEMANAS_DEFECTO)
    except ValueError:
        semanas = SEMANAS_DEFECTO
    if semanas not in OPCIONES_SEMANAS:
        semanas = SEMANAS_DEFECTO
    sistema = fuente.get("sistema") or ""
    if sistema not in multiadmin_nps.NOMBRES:
        sistema = ""
    estado = fuente.get("estado") or "pendiente"
    if estado not in FILTROS_ESTADO:
        estado = "pendiente"
    try:
        semana = date.fromisoformat(fuente.get("semana") or "")
    except ValueError:
        semana = None
    return {"semanas": semanas, "sistema": sistema, "estado": estado, "semana": semana,
            "prueba": fuente.get("prueba") == "1"}


def _url_vista(filtros, ancla=""):
    params = {"semanas": filtros["semanas"], "estado": filtros["estado"]}
    if filtros["sistema"]:
        params["sistema"] = filtros["sistema"]
    if filtros["semana"]:
        params["semana"] = filtros["semana"].isoformat()
    if filtros["prueba"]:
        params["prueba"] = "1"
    return url_for("nps_sistemas.index", **params) + (f"#{ancla}" if ancla else "")


def _fecha(creado_ms):
    if creado_ms is None:
        return ""
    return datetime.fromtimestamp(creado_ms / 1000, nps_calculo.ZONA).strftime("%d/%m/%Y %H:%M")


def _detractores(por_sistema, lunes, filtros):
    filas = []
    for clave, datos in por_sistema.items():
        if filtros["sistema"] and clave != filtros["sistema"]:
            continue
        for r in datos.get("respuestas") or []:
            if not nps_calculo.es_detractor(r) or r.get("creado_ms") is None:
                continue
            semana = nps_calculo.lunes_de(r["creado_ms"])
            if semana not in lunes or (filtros["semana"] and semana != filtros["semana"]):
                continue
            filas.append(dict(r, sistema=clave, sistema_nombre=multiadmin_nps.NOMBRES[clave]))
    filas.sort(key=lambda f: f["creado_ms"], reverse=True)
    return filas


@nps_sistemas_bp.route("/nps-sistemas/", methods=["GET"])
def index():
    filtros = _filtros(request.args)
    lunes = nps_calculo.semanas(filtros["semanas"])
    desde_ms, hasta_ms = nps_calculo.rango_ms(lunes)
    por_sistema = multiadmin_nps.listar_todos(desde_ms, hasta_ms)
    tabla = nps_calculo.tabla(por_sistema, lunes, multiadmin_nps.NOMBRES)

    store, error_store = _store(filtros["prueba"])
    avisos = []
    detractores = _detractores(por_sistema, lunes, filtros)
    seguimientos = {}
    if store and detractores:
        try:
            seguimientos = store.seguimientos([(d["sistema"], d["id"]) for d in detractores])
        except NpsError as exc:
            logger.warning("No se pudo leer el seguimiento de NPS: %s", exc)
            avisos.append(str(exc))
    for d in detractores:
        guardado = seguimientos.get((d["sistema"], d["id"])) or {}
        d["estado"] = guardado.get("estado") or "pendiente"
        d["nota"] = guardado.get("nota") or ""
        d["atendido_por"] = guardado.get("atendido_por") or ""
        d["fecha"] = _fecha(d["creado_ms"])
    conteo_estados = {e: sum(1 for d in detractores if d["estado"] == e) for e in ESTADOS}
    if filtros["estado"] != "todos":
        detractores = [d for d in detractores if d["estado"] == filtros["estado"]]

    return render_template(
        "nps_sistemas.html",
        filtros=filtros,
        lunes=lunes,
        semanas_etiquetas=[nps_calculo.etiqueta_semana(l) for l in lunes],
        semana_en_curso=[nps_calculo.es_semana_en_curso(l) for l in lunes],
        tabla=tabla,
        detractores=detractores,
        conteo_estados=conteo_estados,
        estados=ESTADOS,
        filtros_estado=FILTROS_ESTADO,
        opciones_semanas=OPCIONES_SEMANAS,
        sistemas=multiadmin_nps.SISTEMAS,
        error_store=error_store,
        avisos=avisos,
        atendido_por_defecto=request.cookies.get(COOKIE_POR, "")[:MAX_POR],
        url_vista=_url_vista,
        minimo_confiable=nps_calculo.MINIMO_CONFIABLE,
    )


@nps_sistemas_bp.route("/nps-sistemas/seguimiento", methods=["POST"])
def guardar_seguimiento():
    form = request.form
    filtros = _filtros({
        "semanas": form.get("f_semanas"), "sistema": form.get("f_sistema"), "estado": form.get("f_estado"),
        "semana": form.get("f_semana"), "prueba": form.get("prueba"),
    })
    sistema = form.get("sistema") or ""
    respuesta_id = (form.get("respuesta_id") or "").strip()
    estado = form.get("estado") or ""
    if sistema not in multiadmin_nps.NOMBRES or not respuesta_id or estado not in ESTADOS:
        flash("No se pudo guardar: el detractor o el estado no son válidos.", "warning")
        return redirect(_url_vista(filtros))

    store, error_store = _store(filtros["prueba"])
    if not store:
        flash(f"{error_store} Usa el Modo prueba para probar sin guardar.", "warning")
        return redirect(_url_vista(filtros))

    atendido_por = (form.get("atendido_por") or "").strip()[:MAX_POR]
    try:
        puntaje = float(form.get("puntaje")) if form.get("puntaje") not in (None, "") else None
    except ValueError:
        puntaje = None
    try:
        respondido_ms = int(form.get("respondido_ms") or 0)
    except ValueError:
        respondido_ms = 0
    datos = {
        "estado": estado,
        "nota": (form.get("nota") or "").strip()[:MAX_NOTA],
        "atendido_por": atendido_por,
        "nombre": (form.get("nombre") or "")[:200],
        "telefono": (form.get("telefono") or "")[:40],
        "puntaje": puntaje,
        "comentario": (form.get("comentario") or "")[:2000],
        "respondido_en": datetime.fromtimestamp(respondido_ms / 1000, nps_calculo.ZONA).isoformat() if respondido_ms else None,
    }
    try:
        store.guardar(sistema, respuesta_id, datos)
    except NpsError as exc:
        logger.warning("No se pudo guardar el seguimiento de NPS: %s", exc)
        flash(str(exc), "warning")
        return redirect(_url_vista(filtros))

    nombre = datos["nombre"] or datos["telefono"] or "el detractor"
    sufijo = " (Modo prueba, no se guardó en Supabase)" if filtros["prueba"] else ""
    flash(f"Seguimiento de {nombre} guardado como «{ESTADOS[estado]}»{sufijo}.", "success")
    respuesta = redirect(_url_vista(filtros, ancla="detractores"))
    if atendido_por:
        respuesta.set_cookie(COOKIE_POR, atendido_por, max_age=DIAS_COOKIE_POR * 86400, samesite="Lax")
    return respuesta
