"""Auditoría de chats: muestras aleatorias de Chatwoot auditadas con IA y revisadas por una persona."""

import csv
import hmac
import io
import json
import logging
import os
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, Response, abort, flash, jsonify, redirect, render_template, request, url_for

from utils import auditoria_chats_cola as cola_ejecucion
from utils import auditoria_chats_motor as motor
from utils.auditoria_chats_pauta import CRITERIOS, SATISFACCION
from utils.auditoria_chats_rubrica import (
    PAUTA_VERSION_QA,
    PROCEDIMIENTOS,
    RESULTADOS,
    resultados_criterios,
)
from utils import auditoria_pauta as pautas
from utils.auditoria_chats_manual import version_activa, version_manual
from utils import multiadmin_llamadas
from utils.auditoria_llamadas import (
    guardar_enlaces,
    nombres_en_rango,
    opciones_enlace,
    resumen_llamadas_por_agente,
    vista_enlaces,
)
from utils.auditoria_chats_store import AuditoriaChatsConfigError, AuditoriaChatsError, obtener_store
from utils.auditoria_chats_transcripcion import _etiquetas_adjuntos, _mensajes_v2, mensajes_utiles
from utils.chatwoot_reportes import ChatwootClient, _obtener_timezone, _timezone
from utils.errores import mensaje_error_publico
from utils.auditoria_incidencias import etiqueta as etiqueta_incidencia
from utils import ia_chat
from utils.panel_auditorias_graficos import chats_por_agente, resultados_por_agente
from utils.turnos_trabajo_store import obtener_turnos_configurados

auditoria_chats_bp = Blueprint("auditoria_chats", __name__)
logger = logging.getLogger(__name__)

ESTADOS_LOTE = {
    "muestreando": "Eligiendo chats",
    "auditando": "Auditando",
    "limite_diario": "Límite diario de la IA alcanzado; retoma mañana",
    "completado": "Completado",
    "con_errores": "Completado con errores",
}


# Lotes a la vista en la página principal (los de la cola se ven siempre); el resto queda plegado.
LOTES_VISIBLES = 5


def obtener_chatwoot():
    return ChatwootClient(timeout=15)


def obtener_multiadmin():
    return multiadmin_llamadas


ESTADOS_LLAMADAS = {
    "pendiente": "Sin traer",
    "trayendo": "Trayendo llamadas…",
    "detallando": "Leyendo el detalle de las llamadas…",
    "resumiendo": "Resumiendo las llamadas con IA…",
    "listo": "Listas",
    "error": "Error al traer las llamadas",
    "omitido": "No incluidas (solo chats)",
}


@auditoria_chats_bp.app_template_filter("decimal_es")
def decimal_es(valor, decimales=1):
    if valor is None or valor == "":
        return "—"
    return f"{float(valor):.{decimales}f}".replace(".", ",")


def _store_o_error():
    try:
        return obtener_store(), ""
    except AuditoriaChatsConfigError as exc:
        return None, str(exc)


def _chatwoot_o_error():
    try:
        return obtener_chatwoot(), ""
    except Exception as exc:
        return None, mensaje_error_publico(exc, "Chatwoot no está configurado")


def _parsear_fecha(valor):
    try:
        return date.fromisoformat(str(valor or "").strip())
    except ValueError:
        return None


def _fecha_lote(epoch):
    try:
        return datetime.fromtimestamp(int(epoch), _obtener_timezone(_timezone())).strftime("%d/%m/%Y")
    except (TypeError, ValueError, OSError):
        return ""


def _quiere_json():
    mejor = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return mejor == "application/json" and request.accept_mimetypes["application/json"] > request.accept_mimetypes["text/html"]


SIN_TURNO = "Sin turno asignado"
PAUTA_LOTES_NUEVOS = pautas.PAUTA_MANUAL  # QA-1.1 solo para lotes anteriores o si se elige a mano
# Una llamada evalúa cada chat; el motivo se identifica de a tandas (motor.CHATS_POR_CLASIFICACION por llamada).
LLAMADAS_IA_POR_CHAT = {PAUTA_VERSION_QA: 1 + 1 / motor.CHATS_POR_CLASIFICACION,
                        pautas.PAUTA_MANUAL: 1 + 1 / motor.CHATS_POR_CLASIFICACION}
CUPO_DIARIO_DEFAULT = 20
# Sin AUDITORIA_CHATS_AI_RAZONAMIENTO la auditoría pide razonamiento bajo: el modelo gasta muchos menos tokens
# «pensando». Con «auto» en la variable decide el proveedor.
RAZONAMIENTO_DEFECTO = "low"


def obtener_config_ia():
    return ia_chat.obtener_config_ia(razonamiento_defecto=RAZONAMIENTO_DEFECTO)


def _cupo_diario():
    try:
        return max(0, int(os.getenv("AUDITORIA_CHATS_AI_CUPO_DIARIO", CUPO_DIARIO_DEFAULT)))
    except ValueError:
        return CUPO_DIARIO_DEFAULT


PALABRAS_LLAMADAS = ("llamad", "voz", "voice", "call", "telefon", "phone")


def _es_bandeja_de_llamadas(bandeja):
    campos = ("name", "channel_type", "medium", "provider", "channel_name")
    texto = motor._normalizar_nombre(" ".join(str(bandeja.get(campo) or "") for campo in campos))
    return any(palabra in texto for palabra in PALABRAS_LLAMADAS)


def _listar_bandejas(chatwoot, preferidas=None):
    """Bandejas de Chatwoot y si se preseleccionan.

    Si hay un lote anterior, se marcan las mismas bandejas que se usaron en él (así una
    excepción como una bandeja Voice con SMS se elige una vez y se recuerda). Si no, se
    marcan todas menos las de llamadas o voz.
    """
    listar = getattr(chatwoot, "listar_bandejas", None)
    if not listar:
        return []
    preferidas = {int(b) for b in preferidas or []}
    bandejas = []
    for bandeja in listar() or []:
        if bandeja.get("id") is None:
            continue
        tipo = str(bandeja.get("channel_type") or "").replace("Channel::", "")
        identificador = int(bandeja["id"])
        bandejas.append(
            {
                "id": identificador,
                "nombre": bandeja.get("name") or f"Bandeja {identificador}",
                "tipo": tipo,
                "es_voz": _es_bandeja_de_llamadas(bandeja),
                "marcada": identificador in preferidas if preferidas else not _es_bandeja_de_llamadas(bandeja),
            }
        )
    return sorted(bandejas, key=lambda b: (not b["marcada"], motor._normalizar_nombre(b["nombre"])))


def _agrupar_por_turno(agentes, turnos):
    """Agentes de Chatwoot agrupados en el orden de Turnos de trabajo, más los que no tienen turno.

    Devuelve también los nombres de Turnos de trabajo que no coinciden con ningún agente de Chatwoot.
    """
    grupos = [{"nombre": nombre, "agentes": [a for a in agentes if a["turno"] == nombre]} for nombre in turnos]
    sin_turno = [a for a in agentes if not a["turno"]]
    if sin_turno:
        grupos.append({"nombre": SIN_TURNO, "agentes": sin_turno})

    en_chatwoot = {motor._normalizar_nombre(a["nombre"]) for a in agentes}
    sin_cruce = sorted(
        {n for nombres in turnos.values() for n in nombres if motor._normalizar_nombre(n) not in en_chatwoot},
        key=motor._normalizar_nombre,
    )
    return grupos, sin_cruce


def _avance_lote(store, lote):
    """Avance de un lote sin terminar: {hechos, total, unidad}, o None si aún no hay nada que contar."""
    if lote.get("estado") == "muestreando":
        listos = len(lote.get("agentes_muestreados") or [])
        return {"hechos": listos, "total": len(lote.get("agentes") or []), "unidad": "agentes"} if listos else None
    try:
        conteo = store.contar_chats(lote["id"])
    except AuditoriaChatsError as exc:
        logger.warning("No se pudo contar el avance del lote: %s", exc)
        return None
    return {"hechos": conteo["auditados"], "total": conteo["total"], "unidad": "chats"} if conteo["total"] else None


def _lista_lotes(store, recientes, estado_cola):
    """Lotes para la página principal: primero la cola, en el orden en que se procesa; después los más nuevos."""
    cola = estado_cola["lotes"]
    en_cola = {l["id"] for l in cola}
    filas = []
    for puesto, lote in enumerate(cola + [l for l in recientes if l["id"] not in en_cola], start=1):
        terminado = lote.get("estado") in ("completado", "con_errores")
        if lote["id"] in en_cola:
            if puesto > 1 or not _token_cola():
                texto, tono = f"En cola · puesto {puesto}", ""
            elif estado_cola["reanuda"]:
                texto, tono = "Esperando cupo de la IA", "espera"
            else:
                texto, tono = "En curso", "activo"
        elif terminado:
            texto, tono = ("Terminado con errores", "espera") if lote["estado"] == "con_errores" else ("Terminado", "")
        else:
            texto, tono = "En pausa (fuera de la cola)", "espera"
        filas.append(dict(
            lote, estado_texto=texto, tono=tono, avance=None if terminado else _avance_lote(store, lote),
            contando=lote.get("estado") == "muestreando" and tono == "activo",
        ))
    visibles = max(LOTES_VISIBLES, len(cola))
    return filas[:visibles], filas[visibles:]


@auditoria_chats_bp.route("/auditoria-chats/", methods=["GET"])
def index():
    store, error_store = _store_o_error()
    config_ia = obtener_config_ia()
    chatwoot, error_chatwoot = _chatwoot_o_error()

    turnos = obtener_turnos_configurados()
    agentes, avisos, grupos, sin_cruce, bandejas = [], [], [], [], []

    lotes = []
    if store:
        try:
            lotes = store.listar_lotes()
        except AuditoriaChatsError as exc:
            avisos.append(mensaje_error_publico(exc, "No se pudieron leer los lotes guardados"))
    bandejas_ultimo_lote = next(
        ((l.get("alcance_detalle") or {}).get("bandejas") for l in lotes if (l.get("alcance_detalle") or {}).get("bandejas")),
        None,
    )

    if chatwoot:
        try:
            agentes = sorted(
                motor.resolver_agentes("todos", {}, chatwoot.listar_agentes(), turnos)[0],
                key=lambda a: motor._normalizar_nombre(a["nombre"]),
            )
            grupos, sin_cruce = _agrupar_por_turno(agentes, turnos)
            bandejas = _listar_bandejas(chatwoot, preferidas=bandejas_ultimo_lote)
        except Exception as exc:
            logger.warning("No se pudieron listar los agentes de Chatwoot: %s", exc)
            error_chatwoot = mensaje_error_publico(exc, "No se pudieron listar los agentes de Chatwoot")

    manual_cargado = True
    version = version_activa(store) if store else version_manual()
    if store and PAUTA_LOTES_NUEVOS in motor.PAUTAS_QA:
        try:
            manual_cargado = bool(store.indice_manual(version))
        except AuditoriaChatsError as exc:
            manual_cargado = False
            avisos.append(mensaje_error_publico(exc, "No se pudo leer el manual de procedimientos"))
    llamadas_por_chat = LLAMADAS_IA_POR_CHAT.get(PAUTA_LOTES_NUEVOS, 1)
    criterio = None
    if store and PAUTA_LOTES_NUEVOS in motor.PAUTAS_QA:
        try:
            criterio = pautas.criterio_vigente(store, "chats")
        except AuditoriaChatsError as exc:
            logger.warning("No se pudo leer el criterio vigente: %s", exc)

    guardados = {}
    if store:
        try:
            guardados = _enlaces_guardados(store)
        except AuditoriaChatsError as exc:
            avisos.append(mensaje_error_publico(exc, "No se pudieron leer los enlaces con Análisis de llamadas"))

    estado_cola = {"lotes": [], "reanuda": None}
    if store:
        try:
            estado_cola = cola_ejecucion.estado_cola(store)
        except AuditoriaChatsError as exc:
            avisos.append(mensaje_error_publico(exc, "No se pudo leer la cola de ejecución"))

    lotes_visibles, lotes_plegados = _lista_lotes(store, lotes, estado_cola)

    hoy_local = datetime.now(_obtener_timezone(_timezone())).date()
    inicio, fin = motor.rango_semana_anterior(hoy_local, _timezone())
    return render_template(
        "auditoria_chats.html",
        enlaces=vista_enlaces(agentes, [], guardados),
        opciones_enlace=opciones_enlace([], guardados),
        origenes_enlace=ORIGENES_ENLACE,
        hay_cola=bool(estado_cola["lotes"]),
        cola_reanuda=_hora_local(estado_cola["reanuda"]),
        cola_activa=bool(_token_cola()),
        agentes=agentes,
        grupos=grupos,
        sin_cruce=sin_cruce,
        bandejas=bandejas,
        cupo_diario=int(_cupo_diario() / llamadas_por_chat),
        manual_cargado=manual_cargado,
        criterio=criterio,
        version_manual=version,
        lotes_visibles=lotes_visibles,
        lotes_plegados=lotes_plegados,
        fecha_lote=_fecha_lote,
        fecha_inicio=inicio.isoformat(),
        fecha_fin=fin.isoformat(),
        chats_por_agente=motor.CHATS_POR_AGENTE_DEFAULT,
        chats_por_agente_max=motor.CHATS_POR_AGENTE_MAX,
        chats_por_agente_tope=motor.TOPE_TODOS_LOS_CHATS,
        error_store=error_store,
        error_chatwoot=error_chatwoot,
        ia_activa=config_ia["activa"],
        ia_modelo=config_ia["model"],
        ia_respaldo=config_ia["model_respaldo"],
        avisos=avisos,
        max_chats_especificos=motor.MAX_CHATS_ESPECIFICOS,
        max_chats_por_analisis=motor.MAX_CHATS_POR_ANALISIS,
        max_agentes_todos_los_chats=motor.MAX_AGENTES_TODOS_LOS_CHATS,
        muestra_base=motor.MUESTRA_BASE,
        puede_crear=bool(store and chatwoot and not error_chatwoot and manual_cargado
                         and (criterio or {}).get("valido", True)),
    )


@auditoria_chats_bp.route("/auditoria-chats/lotes", methods=["POST"])
def crear():
    store, error_store = _store_o_error()
    chatwoot, error_chatwoot = _chatwoot_o_error()
    if not store or not chatwoot:
        flash(error_store or error_chatwoot, "warning")
        return redirect(url_for("auditoria_chats.index"))

    since = _parsear_fecha(request.form.get("fecha_inicio"))
    until = _parsear_fecha(request.form.get("fecha_fin"))
    if not since or not until or since > until:
        flash("Revisa el rango de fechas: la fecha inicial debe ser anterior o igual a la final.", "warning")
        return redirect(url_for("auditoria_chats.index"))

    alcance = request.form.get("alcance", "todos")
    if alcance not in ("todos", "turno", "agentes"):
        alcance = "todos"
    detalle = {}
    if alcance == "turno":
        detalle = {"turno": request.form.get("turno", "")}
    elif alcance == "agentes":
        detalle = {"agentes": request.form.getlist("agentes")}

    try:
        agentes, sin_cruce = motor.resolver_agentes(
            alcance, detalle, chatwoot.listar_agentes(), obtener_turnos_configurados()
        )
    except Exception as exc:
        flash(mensaje_error_publico(exc, "No se pudieron listar los agentes de Chatwoot"), "warning")
        return redirect(url_for("auditoria_chats.index"))

    if not agentes:
        flash("No hay agentes de Chatwoot para ese alcance. Elige un turno con agentes o marca al menos uno.", "warning")
        return redirect(url_for("auditoria_chats.index"))

    # Sin «modo_cantidad» (formulario abierto antes del cambio) vale la casilla «todos» o la cantidad.
    modo = request.form.get("modo_cantidad") or ("todos" if request.form.get("todos_los_chats") == "1" else "fija")
    todos_los_chats = modo == "todos"
    cantidad = modo if modo in ("muestra", "todos") else request.form.get("chats_por_agente", "")
    if not todos_los_chats:
        # Cantidad propia por agente (botones del conteo); los demás usan la muestra o la cantidad fija.
        for agente in agentes:
            propia = str(request.form.get(f"chats_agente_{agente['id']}") or "").strip()
            if propia.isdigit() and int(propia) > 0:
                agente["chats"] = min(int(propia), motor.TOPE_TODOS_LOS_CHATS)
    grande = modo in ("muestra", "todos") or (cantidad.isdigit() and int(cantidad) > motor.CHATS_POR_AGENTE_MAX) or any(
        int(a.get("chats") or 0) > motor.CHATS_POR_AGENTE_MAX for a in agentes
    )
    if grande and len(agentes) > motor.MAX_AGENTES_TODOS_LOS_CHATS:
        flash(
            f"Para la muestra recomendada, más de {motor.CHATS_POR_AGENTE_MAX} chats por agente o todos sus chats, marca hasta "
            f"{motor.MAX_AGENTES_TODOS_LOS_CHATS} agentes por lote.",
            "warning",
        )
        return redirect(url_for("auditoria_chats.index"))

    try:
        disponibles = {b["id"]: b["nombre"] for b in _listar_bandejas(chatwoot)}
    except Exception as exc:
        flash(mensaje_error_publico(exc, "No se pudieron listar las bandejas de Chatwoot"), "warning")
        return redirect(url_for("auditoria_chats.index"))
    if disponibles:
        bandejas = sorted({int(b) for b in request.form.getlist("bandejas") if str(b).isdigit()} & set(disponibles))
        if not bandejas:
            flash("Marca al menos una bandeja de entrada de chats.", "warning")
            return redirect(url_for("auditoria_chats.index"))
        detalle["bandejas"] = bandejas
        detalle["bandejas_nombres"] = {str(b): disponibles[b] for b in bandejas}

    try:
        lote = motor.crear_lote(
            store,
            since=since,
            until=until,
            alcance=alcance,
            detalle=detalle,
            chats_por_agente=cantidad,
            agentes=agentes,
            config_ia=obtener_config_ia(),
            pauta_version=PAUTA_LOTES_NUEVOS,
            incluir_llamadas=_incluir_llamadas(),
            en_cola=True,
        )
    except AuditoriaChatsError as exc:
        flash(mensaje_error_publico(exc, "No se pudo crear el lote"), "warning")
        return redirect(url_for("auditoria_chats.index"))

    if _incluir_llamadas():
        elegidos = {a["id"]: request.form.get(f"enlace_{a['id']}") for a in agentes if f"enlace_{a['id']}" in request.form}
        previos = {a["id"]: request.form.get(f"enlace_previo_{a['id']}") for a in agentes}
        try:
            guardar_enlaces(store, [a for a in agentes if a["id"] in elegidos], elegidos, previos)
        except AuditoriaChatsError as exc:
            flash(mensaje_error_publico(exc, "No se pudieron guardar los enlaces con Análisis de llamadas"), "warning")

    if sin_cruce:
        flash(
            "Estos integrantes del turno no se encontraron en Chatwoot y no se auditarán: " + ", ".join(sin_cruce),
            "warning",
        )
    return redirect(url_for("auditoria_chats.ver_lote", lote_id=lote["id"]))


@auditoria_chats_bp.route("/auditoria-chats/conteo", methods=["POST"])
def contar_chats():
    """Análisis previo: cuántos chats tiene cada agente marcado en el período y las bandejas elegidas."""
    store, error_store = _store_o_error()
    chatwoot, error_chatwoot = _chatwoot_o_error()
    if not store or not chatwoot:
        return jsonify({"error": error_store or error_chatwoot}), 503

    since = _parsear_fecha(request.form.get("fecha_inicio"))
    until = _parsear_fecha(request.form.get("fecha_fin"))
    if not since or not until or since > until:
        return jsonify({"error": "Revisa el rango de fechas."}), 400
    ids = request.form.getlist("agentes")
    if not ids:
        return jsonify({"error": "Marca al menos un agente."}), 400
    if len(ids) > motor.MAX_AGENTES_TODOS_LOS_CHATS:
        return jsonify({"error": f"Marca hasta {motor.MAX_AGENTES_TODOS_LOS_CHATS} agentes para contar sus chats."}), 400

    try:
        agentes, _ = motor.resolver_agentes(
            "agentes", {"agentes": ids}, chatwoot.listar_agentes(), obtener_turnos_configurados()
        )
        desde, hasta = motor.rango_epochs(since, until)
        bandejas = [int(b) for b in request.form.getlist("bandejas") if str(b).isdigit()]
        pagina = max(1, int(request.form.get("pagina") or 1)) if str(request.form.get("pagina") or "1").isdigit() else 1
        filas = [
            {"id": a["id"], "nombre": a["nombre"],
             **motor.contar_chats_de_agente(store, chatwoot, a["id"], desde, hasta, bandejas, desde_pagina=pagina)}
            for a in agentes
        ]
    except Exception as exc:
        return jsonify({"error": mensaje_error_publico(exc, "No se pudieron contar los chats en Chatwoot")}), 502
    return jsonify({"agentes": filas, "tope": motor.TOPE_TODOS_LOS_CHATS})


@auditoria_chats_bp.route("/auditoria-chats/conteo/analizar", methods=["POST"])
def analizar_auditables():
    """Lee una tanda de chats de un agente y aplica las reglas de descarte de los lotes; no guarda nada."""
    chatwoot, error_chatwoot = _chatwoot_o_error()
    if not chatwoot:
        return jsonify({"error": error_chatwoot}), 503
    agente_id = request.form.get("agente_id", "")
    ids = [int(i) for i in request.form.getlist("ids") if str(i).isdigit()]
    if not agente_id.isdigit() or not ids:
        return jsonify({"error": "Faltan el agente o los chats a analizar."}), 400
    if len(ids) > motor.MAX_CHATS_POR_ANALISIS:
        return jsonify({"error": f"Envía hasta {motor.MAX_CHATS_POR_ANALISIS} chats por tanda."}), 400
    agente = {"id": int(agente_id), "nombre": request.form.get("agente_nombre", "")}
    return jsonify(motor.analizar_auditables(chatwoot, agente, ids))


@auditoria_chats_bp.route("/auditoria-chats/lotes/especificos", methods=["POST"])
def crear_especificos():
    """Lote con los chats que se indican (enlaces o números de conversación de Chatwoot)."""
    store, error_store = _store_o_error()
    chatwoot, error_chatwoot = _chatwoot_o_error()
    if not store or not chatwoot:
        flash(error_store or error_chatwoot, "warning")
        return redirect(url_for("auditoria_chats.index"))

    ids, invalidos = motor.ids_de_conversaciones(request.form.get("chats", ""))
    if not ids:
        flash("Pega al menos un enlace o número de chat de Chatwoot.", "warning")
        return redirect(url_for("auditoria_chats.index"))
    try:
        bandejas = {str(b["id"]): b["nombre"] for b in _listar_bandejas(chatwoot)}
    except Exception:  # noqa: BLE001 - el canal solo da contexto a la IA
        bandejas = {}
    try:
        lote = motor.crear_lote_especificos(
            store,
            conversaciones=ids,
            config_ia=obtener_config_ia(),
            pauta_version=PAUTA_LOTES_NUEVOS,
            en_cola=True,
            bandejas_nombres=bandejas,
        )
    except AuditoriaChatsError as exc:
        flash(mensaje_error_publico(exc, "No se pudo crear el lote"), "warning")
        return redirect(url_for("auditoria_chats.index"))

    if invalidos:
        flash("Se ignoró lo que no es un enlace o número de chat: " + ", ".join(invalidos[:10]), "warning")
    if len(ids) > motor.MAX_CHATS_ESPECIFICOS:
        flash(f"Solo se auditan los primeros {motor.MAX_CHATS_ESPECIFICOS} chats.", "warning")
    return redirect(url_for("auditoria_chats.ver_lote", lote_id=lote["id"]))


def _cargar_lote_o_404(store, lote_id, con_reservas=False):
    try:
        lote = store.obtener_lote(lote_id, con_reservas=con_reservas)
    except AuditoriaChatsError:
        lote = None
    if not lote:
        abort(404)
    return lote


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>", methods=["GET"])
def ver_lote(lote_id):
    store, error_store = _store_o_error()
    if not store:
        abort(404)
    lote = _cargar_lote_o_404(store, lote_id)
    chats = store.listar_chats(lote_id)
    vigentes = [c for c in chats if c.get("estado") != "descartado"]
    cola = [c for c in vigentes if c.get("por_revisar") and c.get("estado") != "revisado"]
    progreso = motor._progreso(chats)
    porcentaje = round(progreso["auditados"] * 100 / progreso["total"]) if progreso["total"] else 0
    terminado = lote.get("estado") in ("completado", "con_errores") and not progreso["pendientes"]
    pauta = pautas.pauta_de_lote(lote)
    contexto_llamadas = _contexto_llamadas(store, lote, chats) if motor.es_lote_qa(lote) else {}
    if contexto_llamadas.get("llamadas_en_curso"):
        terminado = False

    posicion_cola = None
    reanuda_cola = None
    if lote.get("en_cola"):
        estado_cola = cola_ejecucion.estado_cola(store)
        ids = [l["id"] for l in estado_cola["lotes"]]
        posicion_cola = ids.index(lote["id"]) + 1 if lote["id"] in ids else None
        if posicion_cola == 1:
            reanuda_cola = _hora_local(estado_cola["reanuda"])

    return render_template(
        "auditoria_chats_lote.html",
        **contexto_llamadas,
        posicion_cola=posicion_cola,
        reanuda_cola=reanuda_cola,
        cola_activa=bool(_token_cola()),
        lote=lote,
        estado_texto=ESTADOS_LOTE.get(lote.get("estado"), lote.get("estado")),
        fecha_lote=_fecha_lote,
        resumen=motor.resumen_por_agente(chats, pauta),
        es_qa=motor.es_lote_qa(lote),
        feedback=motor.feedback_por_agente(chats),
        feedback_qa=motor.feedback_por_agente_qa(chats, pauta) if motor.es_lote_qa(lote) else [],
        pauta=pauta,
        criterio=pautas.criterio_de_lote(lote),
        estados_qa=pauta.estados,
        estado_efectivo=motor.estado_efectivo,
        qa_efectivo=motor.qa_efectivo,
        todos=sorted(vigentes, key=lambda c: (motor._normalizar_nombre(c.get("agente_nombre", "")), str(c.get("conversacion_fecha") or ""))),
        valoracion=motor.valoracion,
        valoraciones=motor.VALORACIONES,
        cola=sorted(cola, key=lambda c: (c.get("motivo_revision") != "marcado", c.get("ia_nota") or 0)),
        progreso=progreso,
        porcentaje=porcentaje,
        terminado=terminado,
        muestreados=lote.get("agentes_muestreados") or [],
        seleccion=_seleccion_por_agente(lote, chats),
        errores=[c for c in vigentes if c.get("estado") == "error"],
        ia_activa=obtener_config_ia()["activa"],
        consumo=motor.consumo_ia(chats),
    )


def _seleccion_por_agente(lote, chats):
    """Por agente: chats sin auditar del período, descartados al leerlos, auditables (estimados mientras quede
    algo sin leer) y elegidos. [] si el período no se listó entero."""
    detalle = lote.get("alcance_detalle") or {}
    if not (detalle.get("periodo_completo") or detalle.get("todos_los_chats")):
        return []
    muestreados = {int(m["id"]): m for m in lote.get("agentes_muestreados") or []}
    filas = []
    for agente in lote.get("agentes") or []:
        fila = {"nombre": agente.get("nombre", ""), "encontrados": None}
        muestreado = muestreados.get(int(agente["id"]))
        if muestreado:
            estados = Counter(c.get("estado") for c in chats if c.get("agente_id") == agente["id"])
            total, descartados = int(muestreado.get("encontrados") or 0), estados["descartado"]
            elegidos = sum(estados.values()) - descartados
            leidos = elegidos - estados["pendiente"] - estados["procesando"] + descartados
            fila.update(
                encontrados=total, descartados=descartados, elegidos=elegidos, exacto=leidos >= total,
                auditables=round(total * (leidos - descartados) / leidos) if leidos else None,
            )
        filas.append(fila)
    return filas


LOGO_INFORME = "informe-logo.svg"
LOGO_INFORME_DEFAULT = "brand/compinche-logo.png"


def _logo_informe():
    propio = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", LOGO_INFORME)
    return LOGO_INFORME if os.path.exists(propio) else LOGO_INFORME_DEFAULT


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/informe", methods=["GET"])
def informe(lote_id):
    """Informe imprimible del lote (mensajes y llamadas) para guardar como PDF."""
    store, _ = _store_o_error()
    if not store:
        abort(404)
    lote = _cargar_lote_o_404(store, lote_id)
    if not motor.es_lote_qa(lote):
        abort(404)
    chats = store.listar_chats(lote_id)
    llamadas = store.listar_llamadas(lote_id)
    agente_id = request.args.get("agente", "")
    if agente_id:
        # Informe individual: el mismo informe con solo los chats y las llamadas de ese agente.
        agente = next((a for a in lote.get("agentes") or [] if str(a["id"]) == agente_id), None)
        if not agente:
            abort(404)
        lote = dict(lote, agentes=[agente])
        chats = [c for c in chats if str(c.get("agente_id")) == agente_id]
        llamadas = [l for l in llamadas if str(l.get("agente_id")) == agente_id]
    auditados = [c for c in chats if c.get("estado") in motor.ESTADOS_AUDITADOS]
    contexto = _contexto_llamadas(store, lote, chats)
    nombres = {int(a["id"]): a.get("nombre", "") for a in lote.get("agentes") or []}
    pauta = pautas.pauta_de_lote(lote)
    estados = {clave: 0 for clave in pauta.estados}
    for chat in auditados:
        estado = motor.estado_efectivo(chat)
        if estado in estados:
            estados[estado] += 1
    def _media_puntaje(filas):
        valores = [float(l["puntaje"]) for l in filas if l.get("puntaje") is not None]
        return round(sum(valores) / len(valores), 1) if valores else None

    qas = [q for q in (motor.qa_consolidado(c) for c in auditados) if q is not None]

    return render_template(
        "auditoria_chats_informe.html",
        lote=lote,
        individual=bool(agente_id),
        fecha_lote=_fecha_lote,
        generado=datetime.now(_obtener_timezone(_timezone())).strftime("%d/%m/%Y %H:%M"),
        logo=_logo_informe(),
        pauta=pauta,
        estados_qa=pauta.estados,
        estado_efectivo=motor.estado_efectivo,
        qa_efectivo=motor.qa_efectivo,
        total={
            "chats": len(auditados),
            "qa_medio": round(sum(qas) / len(qas), 1) if qas else None,
            "estados": estados,
            "llamadas": len(llamadas),
            "puntaje_conversacion": _media_puntaje([l for l in llamadas if not l.get("sin_conversacion")]),
            "puntaje_buzon": _media_puntaje([l for l in llamadas if l.get("sin_conversacion")]),
            "sin_conversacion": sum(1 for l in llamadas if l.get("sin_conversacion")),
        },
        chats_auditados=sorted(auditados, key=lambda c: (c.get("agente_nombre") or "", c.get("conversacion_fecha") or "")),
        llamadas=sorted(llamadas, key=lambda l: (nombres.get(int(l["agente_id"]), ""), l.get("fecha") or "")),
        nombres=nombres,
        url_chatwoot=_url_ticket(),
        reparto_agentes=chats_por_agente(auditados),
        resultados_agentes=resultados_por_agente(auditados, {lote["id"]: pauta}),
        **contexto,
    )


def _incluir_llamadas():
    """La casilla envía «0» (campo oculto) y «1» si está marcada; sin el campo se incluyen."""
    valores = request.form.getlist("incluir_llamadas")
    return valores[-1] == "1" if valores else True


ORIGENES_ENLACE = {
    "guardado": "Enlace registrado",
    "sugerido": "Sugerido por nombre",
    "": "Sin enlace",
}


def _enlaces_guardados(store):
    return {n: v.get("chatwoot_agente_id") for n, v in store.emparejamientos().items()}


@auditoria_chats_bp.route("/auditoria-chats/llamadas/enlaces")
def enlaces_llamadas():
    """Nombres de Análisis de llamadas en el rango y el enlace propuesto para cada agente de Chatwoot."""
    store, error_store = _store_o_error()
    chatwoot, error_chatwoot = _chatwoot_o_error()
    if not store or not chatwoot:
        return jsonify({"error": error_store or error_chatwoot, "opciones": [], "llamadas": {}, "enlaces": {}})
    since = _parsear_fecha(request.args.get("fecha_inicio"))
    until = _parsear_fecha(request.args.get("fecha_fin"))
    if not since or not until or since > until:
        return jsonify({"error": "Revisa el rango de fechas.", "opciones": [], "llamadas": {}, "enlaces": {}})
    tz = _obtener_timezone(_timezone())
    desde = motor._epoch(since, datetime.min.time(), tz)
    hasta = motor._epoch(until, datetime.max.time().replace(microsecond=0), tz)

    error = ""
    llamadas = {}
    try:
        agentes = motor.resolver_agentes("todos", {}, chatwoot.listar_agentes(), {})[0]
        guardados = _enlaces_guardados(store)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": mensaje_error_publico(exc, "No se pudieron listar los agentes"), "opciones": [], "llamadas": {}, "enlaces": {}})
    try:
        llamadas = nombres_en_rango(obtener_multiadmin(), desde, hasta)
    except Exception as exc:  # noqa: BLE001
        logger.warning("No se pudieron leer los nombres de Análisis de llamadas: %s", exc)
        error = mensaje_error_publico(exc, "No se pudieron leer los nombres de Análisis de llamadas")
    enlaces = vista_enlaces(agentes, llamadas, guardados)
    return jsonify(
        {
            "error": error,
            "opciones": opciones_enlace(llamadas, guardados),
            "llamadas": llamadas,
            "enlaces": {str(k): v for k, v in enlaces.items()},
            "origenes": ORIGENES_ENLACE,
        }
    )


def _token_cola():
    return os.getenv("AUDITORIA_CHATS_COLA_TOKEN", "").strip()


def _hora_local(fecha):
    if not fecha:
        return ""
    return fecha.astimezone(_obtener_timezone(_timezone())).strftime("%d/%m %H:%M")


def _url_ticket():
    chatwoot, _ = _chatwoot_o_error()
    return chatwoot.url_conversacion if chatwoot else None


def _contexto_llamadas(store, lote, chats):
    """Llamadas de Multiadmin y feedback por agente de mensajes y llamadas (lotes QA-1.1)."""
    try:
        llamadas = store.listar_llamadas(lote["id"])
    except AuditoriaChatsError as exc:
        logger.warning("No se pudieron leer las llamadas del lote: %s", exc)
        llamadas = []
    metricas = {int(m["agente_id"]): m for m in resumen_llamadas_por_agente(llamadas)}
    resumen_ia = lote.get("feedback_llamadas") or {}
    feedback_chats = {
        int(f["agente_id"]): f for f in motor.feedback_por_agente_qa(chats, pautas.pauta_de_lote(lote))
    }
    estado = lote.get("llamadas_estado") or "pendiente"
    resumen_chats = (lote.get("alcance_detalle") or {}).get("resumen_chats") or {}

    feedback_agentes = []
    for agente in lote.get("agentes") or []:
        agente_id = int(agente["id"])
        bloque = {
            "agente_id": agente_id,
            "nombre": agente.get("nombre", ""),
            "chats": feedback_chats.get(agente_id),
            "llamadas": metricas.get(agente_id),
            "resumen_llamadas": resumen_ia.get(str(agente_id)),
            "resumen_chats": resumen_chats.get(str(agente_id)),
        }
        if bloque["chats"] or bloque["llamadas"]:
            feedback_agentes.append(bloque)

    return {
        "llamadas_estado": estado,
        "llamadas_estado_texto": ESTADOS_LLAMADAS.get(estado, estado),
        "llamadas_en_curso": estado in ("trayendo", "detallando", "resumiendo"),
        "llamadas_error": lote.get("llamadas_error"),
        "llamadas_metricas": [dict(m, nombre=next((a.get("nombre") for a in lote.get("agentes") or [] if int(a["id"]) == m["agente_id"]), "")) for m in metricas.values()],
        "agentes_sin_llamadas": [a for a in lote.get("agentes") or [] if int(a["id"]) not in metricas],
        "llamadas_sin_emparejar": lote.get("llamadas_sin_emparejar") or {},
        "feedback_agentes": feedback_agentes,
        "url_ticket": _url_ticket(),
    }


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/llamadas", methods=["POST"])
def traer_llamadas(lote_id):
    store, _ = _store_o_error()
    if not store:
        abort(404)
    lote = _cargar_lote_o_404(store, lote_id)
    if not motor.es_lote_qa(lote):
        abort(404)
    if lote.get("llamadas_estado") == "error":
        motor.reanudar_llamadas(store, lote_id)
        flash("Se retomará la carga de llamadas donde quedó. Pulsa «Procesar lote».", "success")
    else:
        motor.reiniciar_llamadas(store, lote_id)
        flash("Se volverán a traer las llamadas de Multiadmin. Pulsa «Procesar lote».", "success")
    return redirect(url_for("auditoria_chats.ver_lote", lote_id=lote_id))


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/emparejar", methods=["POST"])
def emparejar_agente(lote_id):
    store, _ = _store_o_error()
    if not store:
        abort(404)
    lote = _cargar_lote_o_404(store, lote_id)
    nombre = " ".join(str(request.form.get("agent_number") or "").split())
    try:
        agente_id = int(request.form.get("agente_id", ""))
    except ValueError:
        agente_id = None
    ids_lote = {int(a["id"]) for a in lote.get("agentes") or []}
    if not motor.es_lote_qa(lote) or not nombre or agente_id not in ids_lote:
        flash("Elige el agente y el nombre de Multiadmin que le corresponde.", "warning")
        return redirect(url_for("auditoria_chats.ver_lote", lote_id=lote_id))
    motor.emparejar_a_mano(store, lote_id, nombre, agente_id)
    flash(f"«{nombre}» quedó emparejado. Pulsa «Procesar lote» para traer sus llamadas.", "success")
    return redirect(url_for("auditoria_chats.ver_lote", lote_id=lote_id))


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/paso", methods=["POST"])
def paso(lote_id):
    store, error_store = _store_o_error()
    chatwoot, error_chatwoot = _chatwoot_o_error()
    if not store or not chatwoot:
        resultado = {"accion": "error", "estado": "", "mensaje": error_store or error_chatwoot, "esperar_segundos": 0}
    else:
        _cargar_lote_o_404(store, lote_id)
        try:
            resultado = motor.ejecutar_paso(
                store, lote_id, chatwoot, obtener_config_ia(), multiadmin=obtener_multiadmin()
            )
        except AuditoriaChatsError as exc:
            logger.warning("Fallo en un paso de auditoría de chats: %s", exc)
            resultado = {
                "accion": "error",
                "estado": "",
                "mensaje": mensaje_error_publico(exc, "No se pudo avanzar el lote"),
                "esperar_segundos": 0,
            }

    if _quiere_json():
        return jsonify(resultado)
    if resultado.get("mensaje"):
        flash(resultado["mensaje"], "warning" if resultado.get("accion") in ("error", "configuracion") else "success")
    return redirect(url_for("auditoria_chats.ver_lote", lote_id=lote_id))


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/resumen-chats", methods=["POST"])
def resumen_chats(lote_id):
    """Vuelve a pedir a la IA el resumen de fuertes, mejoras y recomendaciones de cada agente."""
    store, error_store = _store_o_error()
    if not store:
        flash(error_store, "warning")
        return redirect(url_for("auditoria_chats.index"))
    lote = _cargar_lote_o_404(store, lote_id)
    if not motor.regenerar_resumen_chats(store, lote_id):
        abort(404)
    flash(
        "Los resúmenes por agente se generan solos en la cola (una llamada a la IA por agente)."
        if lote.get("en_cola") else
        "Pulsa «Procesar lote» para generar los resúmenes por agente (una llamada a la IA por agente).",
        "success",
    )
    return redirect(url_for("auditoria_chats.ver_lote", lote_id=lote_id))


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/estado", methods=["GET"])
def estado_lote(lote_id):
    """Progreso y consumo de IA del lote, sin avanzarlo: la página de un lote en cola lo consulta cada tanto."""
    store, error_store = _store_o_error()
    if not store:
        return jsonify({"error": error_store}), 503
    _cargar_lote_o_404(store, lote_id)
    return jsonify(motor.estado_lote(store, lote_id))


@auditoria_chats_bp.route("/auditoria-chats/cola/procesar", methods=["POST"])
def procesar_cola():
    """Disparador de la cola (lo llama pg_cron cada minuto con `Authorization: Bearer <token>`)."""
    token = _token_cola()
    if not token:
        abort(404)
    recibido = request.headers.get("Authorization", "")
    if not hmac.compare_digest(recibido.encode(), f"Bearer {token}".encode()):
        return jsonify({"estado": "no_autorizado"}), 401

    store, error_store = _store_o_error()
    chatwoot, error_chatwoot = _chatwoot_o_error()
    if not store or not chatwoot:
        return jsonify({"estado": "error", "mensaje": error_store or error_chatwoot}), 503
    # La IA de cada paso recibe solo el tiempo que queda hasta el corte de Vercel.
    config_ia = dict(obtener_config_ia(), vence=time.monotonic() + cola_ejecucion.SEGUNDOS_MAXIMOS)
    multiadmin = obtener_multiadmin()

    def ejecutar(lote_id):
        return motor.ejecutar_paso(store, lote_id, chatwoot, config_ia, multiadmin=multiadmin)

    try:
        resultado = cola_ejecucion.procesar_cola(store, ejecutar)
    except AuditoriaChatsError as exc:
        logger.warning("Fallo al procesar la cola de auditoría de chats: %s", exc)
        return jsonify({"estado": "error", "mensaje": mensaje_error_publico(exc, "No se pudo leer la cola")}), 503
    return jsonify(resultado)


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/cola", methods=["POST"])
def cambiar_cola(lote_id):
    store, error_store = _store_o_error()
    if not store:
        abort(404)
    lote = _cargar_lote_o_404(store, lote_id)
    poner = request.form.get("accion") == "poner"
    cambios = {"en_cola": poner, "cola_error": None}
    if poner and lote.get("estado") == "limite_diario":
        # Guardar cambia la fecha del lote y parecería que agotó el cupo de hoy: se intenta de una vez y,
        # si de verdad no hay cupo, vuelve a quedar en espera.
        cambios["estado"] = "auditando"
    store.actualizar_lote(lote_id, cambios)
    flash(
        "El lote quedó en la cola de ejecución: se procesará solo, en orden." if poner else "El lote salió de la cola.",
        "success",
    )
    return redirect(url_for("auditoria_chats.ver_lote", lote_id=lote_id))


# ---------------------------------------------------------------------------
# Revisión humana, exportación, borrado e historial
# ---------------------------------------------------------------------------

SEMANAS_HISTORIAL = 8
MAX_REVISOR = 80
MAX_COMENTARIO = 2000


def _cargar_chat_o_404(store, chat_id):
    try:
        chat = store.obtener_chat(chat_id)
    except AuditoriaChatsError:
        chat = None
    if not chat:
        abort(404)
    return chat


def _siguiente_por_revisar(store, lote_id, excluir_id):
    for chat in store.listar_chats(lote_id):
        if chat["id"] != excluir_id and chat.get("por_revisar") and chat.get("estado") not in ("revisado", "descartado"):
            return chat
    return None


def _mensajes_para_vista(mensajes, incluir_internos=False):
    """Mensajes para mostrar. En la pauta QA también las notas internas y los eventos del sistema,
    porque la IA puede citarlos como evidencia."""
    tz = _obtener_timezone(_timezone())
    vista = []
    for mensaje in _mensajes_v2(mensajes) if incluir_internos else mensajes_utiles(mensajes):
        es_agente = mensaje.get("message_type") == 1
        es_sistema = mensaje.get("message_type") == 2
        remitente = mensaje.get("sender") if isinstance(mensaje.get("sender"), dict) else {}
        if es_sistema:
            autor = "Sistema"
        else:
            autor = remitente.get("name") or ("Agente" if es_agente else "Cliente")
            if mensaje.get("private"):
                autor = f"Nota interna · {autor}"
        vista.append(
            {
                "id": f"m{mensaje.get('id')}",
                "es_agente": es_agente,
                "es_interno": es_sistema or bool(mensaje.get("private")),
                "autor": autor,
                "hora": datetime.fromtimestamp(int(mensaje.get("created_at") or 0), tz).strftime("%d/%m %H:%M"),
                "texto": " ".join(
                    p for p in [str(mensaje.get("content") or "").strip(), *_etiquetas_adjuntos(mensaje)] if p
                ),
            }
        )
    return vista


@auditoria_chats_bp.route("/auditoria-chats/chat/<chat_id>", methods=["GET"])
def ver_chat(chat_id):
    store, _ = _store_o_error()
    if not store:
        abort(404)
    chat = _cargar_chat_o_404(store, chat_id)
    lote = _cargar_lote_o_404(store, chat["batch_id"])

    es_qa = motor.es_lote_qa(lote)
    pauta = pautas.pauta_de_lote(lote)
    mensajes, url_chatwoot = [], ""
    chatwoot, error_chatwoot = _chatwoot_o_error()
    if chatwoot:
        url_chatwoot = chatwoot.url_conversacion(chat["conversation_id"])
        try:
            mensajes = _mensajes_para_vista(
                chatwoot.mensajes_de_conversacion(chat["conversation_id"]), incluir_internos=es_qa
            )
        except Exception as exc:
            logger.warning("No se pudo leer el chat %s: %s", chat["conversation_id"], exc)
            error_chatwoot = mensaje_error_publico(exc, "No se pudo leer el chat en Chatwoot")

    return render_template(
        "auditoria_chats_chat.html",
        chat=chat,
        lote=lote,
        resultado=chat.get("ia_resultado") or {},
        valoracion=motor.valoracion(chat) if chat.get("estado") in motor.ESTADOS_AUDITADOS else None,
        valoraciones=motor.VALORACIONES,
        criterios=CRITERIOS,
        satisfacciones=SATISFACCION,
        mensajes=mensajes,
        error_chatwoot=error_chatwoot,
        url_chatwoot=url_chatwoot,
        siguiente=_siguiente_por_revisar(store, lote["id"], chat["id"]),
        es_qa=es_qa,
        pauta=pauta,
        criterio=pautas.criterio_de_lote(lote),
        motivo_nombre_opcional=pautas.MOTIVO_NOMBRE_OPCIONAL,
        etiqueta_incidencia=etiqueta_incidencia,
        resultados_qa=RESULTADOS,
        etiquetas_resultados=pauta.etiquetas_resultados,
        estados_qa=pauta.estados,
        fallas_criticas=pauta.fallas,
        procedimientos=PROCEDIMIENTOS,
        criterios_efectivos=motor.criterios_efectivos(chat) if es_qa else {},
        estado_precargado=_estado_precargado(chat, pauta) if es_qa else None,
    )


def _calculo_revisado(chat, pauta, criterios=None, fallas=None):
    resultado = chat.get("ia_resultado") or {}
    if fallas is None:
        fallas = (chat.get("revision") or {}).get("fallas") or {}
    confirmadas = sum(1 for v in fallas.values() if v == "confirmada")
    return pauta.calcular(
        motor.criterios_efectivos(chat) if criterios is None else criterios, confirmadas, 0,
        resultado.get("falta_evidencia_esencial", False),
    )


def _estado_precargado(chat, pauta):
    """Estado sugerido para el formulario de revisión: el del revisor, si no el recalculado."""
    if chat.get("estado_final"):
        return chat["estado_final"]
    calculo = _calculo_revisado(chat, pauta)
    return calculo["estado"] if calculo["estado"] in pauta.estados_finales or pauta.es_manual else None


DECISIONES_FALLA = ("confirmada", "descartada")


def _revisar_qa(store, chat, lote, revisor, satisfaccion, comentario):
    """Guarda la revisión de un chat con rúbrica (QA-1.1 o del manual). Devuelve un error o None si se guardó."""
    pauta = pautas.pauta_de_lote(lote)
    resultado = chat.get("ia_resultado") or {}
    originales = resultados_criterios(resultado)
    criterios, corregidos = {}, {}
    for item in pauta.items:
        codigo = item["codigo"]
        valor = request.form.get(f"criterio_{codigo}") or originales.get(codigo)
        if valor not in RESULTADOS:
            return f"Elige un resultado válido para {item['etiqueta']}."
        criterios[codigo] = valor
        if valor != originales.get(codigo):
            corregidos[codigo] = valor

    fallas = {}
    for falla in resultado.get("fallas_criticas") or []:
        decision = request.form.get(f"falla_{falla['codigo']}", "")
        if decision not in DECISIONES_FALLA:
            return f"Confirma o descarta la falla crítica {falla['codigo']}."
        fallas[falla["codigo"]] = decision

    calculo = _calculo_revisado(chat, pauta, criterios, fallas)
    if pauta.es_manual:
        # Con la rúbrica del manual el estado sale de la nota, la cobertura y los incidentes confirmados.
        estado_final = calculo["estado"]
    else:
        estado_final = request.form.get("estado_final", "")
        if estado_final not in pauta.estados_finales:
            return "Elige el estado final del chat."
        if any(v == "confirmada" for v in fallas.values()):
            estado_final = "no_aprobado"

    store.actualizar_chat(
        chat["id"],
        {
            "estado": "revisado",
            "revisor": revisor,
            "qa_final": calculo["qa"],
            "estado_final": estado_final,
            "revision": {"criterios": corregidos, "fallas": fallas},
            "satisfaccion_final": satisfaccion,
            "comentario_revisor": comentario,
            "revisado_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    return None


@auditoria_chats_bp.route("/auditoria-chats/chat/<chat_id>", methods=["POST"])
def revisar(chat_id):
    store, _ = _store_o_error()
    if not store:
        abort(404)
    chat = _cargar_chat_o_404(store, chat_id)
    if chat.get("estado") not in ("auditado", "error", "revisado"):
        flash("Este chat todavía no se ha auditado.", "warning")
        return redirect(url_for("auditoria_chats.ver_chat", chat_id=chat_id))

    revisor = " ".join(str(request.form.get("revisor") or "").split())[:MAX_REVISOR]
    satisfaccion = request.form.get("satisfaccion_final", "")
    comentario = str(request.form.get("comentario_revisor") or "").strip()[:MAX_COMENTARIO]
    if (chat.get("ia_resultado") or {}).get("pauta_version") in motor.PAUTAS_QA:
        if not revisor or satisfaccion not in SATISFACCION:
            error = "Indica tu nombre y la satisfacción del cliente."
        else:
            lote = _cargar_lote_o_404(store, chat["batch_id"])
            error = _revisar_qa(store, chat, lote, revisor, satisfaccion, comentario)
        if error:
            flash(error, "warning")
            return redirect(url_for("auditoria_chats.ver_chat", chat_id=chat_id))
        return _tras_revisar(store, chat)
    try:
        nota = int(request.form.get("nota_final", ""))
    except ValueError:
        nota = 0

    if not revisor or not 1 <= nota <= 5 or satisfaccion not in SATISFACCION:
        flash("Indica tu nombre, una nota final de 1 a 5 y la satisfacción del cliente.", "warning")
        return redirect(url_for("auditoria_chats.ver_chat", chat_id=chat_id))

    store.actualizar_chat(
        chat_id,
        {
            "estado": "revisado",
            "revisor": revisor,
            "nota_final": nota,
            "satisfaccion_final": satisfaccion,
            "comentario_revisor": comentario,
            "revisado_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    return _tras_revisar(store, chat)


def _tras_revisar(store, chat):
    flash(f"Chat #{chat['conversation_id']} revisado.", "success")
    siguiente = _siguiente_por_revisar(store, chat["batch_id"], chat["id"])
    if siguiente:
        return redirect(url_for("auditoria_chats.ver_chat", chat_id=siguiente["id"]))
    return redirect(url_for("auditoria_chats.ver_lote", lote_id=chat["batch_id"]))


@auditoria_chats_bp.route("/auditoria-chats/chat/<chat_id>/reintentar", methods=["POST"])
def reintentar(chat_id):
    store, _ = _store_o_error()
    if not store:
        abort(404)
    chat = _cargar_chat_o_404(store, chat_id)
    if chat.get("estado") != "error":
        flash("Solo se pueden reintentar chats con error.", "warning")
    else:
        store.actualizar_chat(
            chat_id,
            {"estado": "pendiente", "intentos": 0, "ia_error": None, "por_revisar": False, "motivo_revision": None},
        )
        store.actualizar_lote(chat["batch_id"], {"estado": "auditando"})
        flash(f"Chat #{chat['conversation_id']} vuelve a la cola.", "success")
    return redirect(url_for("auditoria_chats.ver_lote", lote_id=chat["batch_id"]))


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/reintentar-errores", methods=["POST"])
def reintentar_errores(lote_id):
    store, _ = _store_o_error()
    if not store:
        abort(404)
    _cargar_lote_o_404(store, lote_id)
    errores = [c for c in store.listar_chats(lote_id) if c.get("estado") == "error"]
    for chat in errores:
        store.actualizar_chat(
            chat["id"],
            {"estado": "pendiente", "intentos": 0, "ia_error": None, "por_revisar": False, "motivo_revision": None},
        )
    if errores:
        store.actualizar_lote(lote_id, {"estado": "auditando"})
        flash(f"{len(errores)} chats vuelven a la cola. Pulsa «Procesar lote» para auditarlos.", "success")
    return redirect(url_for("auditoria_chats.ver_lote", lote_id=lote_id))


CAMPOS_DIAGNOSTICO_CHAT = (
    "conversation_id", "agente_id", "agente_nombre", "turno", "conversacion_fecha", "estado", "intentos",
    "ia_error", "ia_nota", "ia_satisfaccion", "por_revisar", "motivo_revision", "nota_final", "created_at", "updated_at",
    "detalle", "ia_qa", "ia_estado", "qa_final", "estado_final",
)


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/diagnostico", methods=["GET"])
def diagnostico(lote_id):
    """JSON para depurar un lote: estados, errores y configuración, sin textos de clientes ni claves."""
    store, _ = _store_o_error()
    if not store:
        abort(404)
    lote = _cargar_lote_o_404(store, lote_id, con_reservas=True)
    chats = store.listar_chats(lote_id)
    config_ia = obtener_config_ia()

    def chat_diagnostico(chat):
        fila = {campo: chat.get(campo) for campo in CAMPOS_DIAGNOSTICO_CHAT}
        resultado = chat.get("ia_resultado") or {}
        fila["ia_criterios"] = resultado.get("criterios")
        fila["ia_confianza"] = resultado.get("confianza")
        fila["ia_modelo"] = resultado.get("modelo")
        fila["ia_tokens"] = resultado.get("tokens")
        if resultado.get("pauta_version") in motor.PAUTAS_QA:
            # Solo resultados y códigos: los comentarios de la IA pueden citar al cliente.
            fila["ia_criterios"] = resultados_criterios(resultado)
            fila["ia_fallas"] = [f.get("codigo") for f in resultado.get("fallas_criticas") or []]
            fila["ia_pct_verificable"] = resultado.get("pct_verificable")
            fila["ia_secciones_manual"] = resultado.get("secciones")
            fila["revision"] = chat.get("revision")
        return fila

    datos = {
        "generado_at": datetime.now(timezone.utc).isoformat(),
        "lote": {
            "id": lote.get("id"),
            "etiqueta": lote.get("etiqueta"),
            "desde": _fecha_lote(lote.get("since")),
            "hasta": _fecha_lote(lote.get("until")),
            "estado": lote.get("estado"),
            "modelo_al_crear": lote.get("modelo"),
            "pauta_version": lote.get("pauta_version"),
            "chats_por_agente": lote.get("chats_por_agente"),
            "alcance": lote.get("alcance"),
            "alcance_detalle": lote.get("alcance_detalle"),
            "agentes": lote.get("agentes"),
            "agentes_muestreados": lote.get("agentes_muestreados"),
            "reservas_restantes": {k: len(v or []) for k, v in (lote.get("reservas") or {}).items()},
        },
        "configuracion": {
            "ia_base_url": config_ia["base_url"],
            "ia_modelo": config_ia["model"],
            "ia_modelo_respaldo": config_ia["model_respaldo"],
            "ia_razonamiento": config_ia["razonamiento"],
            "ia_activa": config_ia["activa"],
            "cupo_diario": _cupo_diario(),
            "zona_horaria": _timezone(),
        },
        "progreso": motor._progreso(chats),
        "consumo_ia": motor.consumo_ia(chats),
        "errores_por_mensaje": _contar_errores(chats),
        "descartes_por_motivo": _contar_descartes(chats),
        "bandejas": _bandejas_para_diagnostico(lote),
        "llamadas": _llamadas_para_diagnostico(store, lote),
        "chats": [chat_diagnostico(c) for c in chats],
    }
    nombre = f"diagnostico_lote_{lote_id[:8]}.json"
    return Response(
        json.dumps(datos, ensure_ascii=False, indent=2, default=str),
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


def _llamadas_para_diagnostico(store, lote):
    """Estado y conteos de las llamadas de Multiadmin, sin textos ni teléfonos."""
    if not motor.es_lote_qa(lote):
        return None
    por_agente = {}
    try:
        llamadas = store.listar_llamadas(lote["id"])
    except AuditoriaChatsError:
        llamadas = []
    for llamada in llamadas:
        fila = por_agente.setdefault(str(llamada.get("agente_id")), {"llamadas": 0, "con_detalle": 0, "sin_conversacion": 0})
        fila["llamadas"] += 1
        fila["con_detalle"] += 1 if llamada.get("detalle_ok") else 0
        fila["sin_conversacion"] += 1 if llamada.get("sin_conversacion") else 0
    return {
        "estado": lote.get("llamadas_estado") or "pendiente",
        "error": lote.get("llamadas_error"),
        "progreso": lote.get("llamadas_progreso"),
        "por_agente": por_agente,
        "sin_emparejar": lote.get("llamadas_sin_emparejar") or {},
        "resumen_ia": {k: ("error" if (v or {}).get("error") else (v or {}).get("modelo")) for k, v in (lote.get("feedback_llamadas") or {}).items()},
    }


def _contar_descartes(chats):
    conteo = {}
    for chat in chats:
        if chat.get("estado") == "descartado":
            motivo = (chat.get("detalle") or {}).get("motivo_descarte") or "sin_motivo_registrado"
            conteo[motivo] = conteo.get(motivo, 0) + 1
    return conteo


def _bandejas_para_diagnostico(lote):
    """Id, nombre y tipo de cada bandeja (sin teléfonos, tokens ni URLs) y si se usó en el lote."""
    chatwoot, _ = _chatwoot_o_error()
    if not chatwoot:
        return []
    usadas = {int(b) for b in (lote.get("alcance_detalle") or {}).get("bandejas") or []}
    try:
        bandejas = _listar_bandejas(chatwoot)
    except Exception as exc:
        logger.warning("No se pudieron listar las bandejas para el diagnóstico: %s", exc)
        return []
    return [
        {"id": b["id"], "nombre": b["nombre"], "tipo": b["tipo"], "parece_voz": b["es_voz"], "en_lote": b["id"] in usadas}
        for b in bandejas
    ]


def _contar_errores(chats):
    conteo = {}
    for chat in chats:
        if chat.get("ia_error"):
            clave = str(chat["ia_error"])[:160]
            conteo[clave] = conteo.get(clave, 0) + 1
    return conteo


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/csv", methods=["GET"])
def exportar_csv(lote_id):
    store, _ = _store_o_error()
    if not store:
        abort(404)
    lote = _cargar_lote_o_404(store, lote_id)
    chatwoot, _ = _chatwoot_o_error()
    columnas, filas = motor.filas_csv(
        lote, store.listar_chats(lote_id), url_conversacion=chatwoot.url_conversacion if chatwoot else None
    )
    salida = io.StringIO()
    escritor = csv.writer(salida)
    escritor.writerow(columnas)
    escritor.writerows(filas)

    tz = _obtener_timezone(_timezone())
    desde = datetime.fromtimestamp(int(lote["since"]), tz).date().isoformat()
    hasta = datetime.fromtimestamp(int(lote["until"]), tz).date().isoformat()
    return Response(
        "﻿" + salida.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="auditoria_chats_{desde}_{hasta}.csv"'},
    )


@auditoria_chats_bp.route("/auditoria-chats/lote/<lote_id>/borrar", methods=["POST"])
def borrar_lote(lote_id):
    store, _ = _store_o_error()
    if not store:
        abort(404)
    lote = _cargar_lote_o_404(store, lote_id)
    try:
        store.borrar_lote(lote_id)
        flash(f"Lote «{lote.get('etiqueta')}» borrado. Sus chats podrán volver a elegirse.", "success")
    except AuditoriaChatsError as exc:
        flash(mensaje_error_publico(exc, "No se pudo borrar el lote"), "warning")
    return redirect(url_for("auditoria_chats.index"))


def _desde_historial():
    return (datetime.now(timezone.utc) - timedelta(weeks=SEMANAS_HISTORIAL)).isoformat()


@auditoria_chats_bp.route("/auditoria-chats/historial", methods=["GET"])
def historial():
    store, aviso = _store_o_error()
    filas = []
    if store:
        try:
            filas = motor.historial_semanal(store.chats_para_historial(_desde_historial()), _timezone())
        except AuditoriaChatsError as exc:
            aviso = mensaje_error_publico(exc, "No se pudo leer el historial")

    semanas = sorted({f["semana"] for f in filas})
    agentes = {}
    for fila in filas:
        agentes.setdefault(fila["agente_nombre"], {})[fila["semana"]] = fila
    return render_template(
        "auditoria_chats_historial.html",
        semanas=semanas,
        agentes=sorted(agentes.items(), key=lambda par: motor._normalizar_nombre(par[0])),
        aviso=aviso,
        semanas_historial=SEMANAS_HISTORIAL,
    )
