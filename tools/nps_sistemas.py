"""NPS por sistema: NPS semanal de cada sistema del multiadmin y seguimiento de detractores."""

import csv
import io
import logging
import re
from datetime import date, datetime

from flask import Blueprint, Response, abort, flash, jsonify, redirect, render_template, request, url_for

from utils import multiadmin_nps, nps_calculo, nps_comentarios, nps_ia, nps_informe, nps_llamadas, nps_periodo
from utils import nps_sugerencias
from utils.nps_informe_store import MemoriaNpsInformeStore, NpsInformeConfigError, NpsInformeError
from utils.nps_informe_store import obtener_store as obtener_store_informes
from utils.nps_seguimiento_store import ESTADOS, MemoriaNpsStore, NpsConfigError, NpsError, obtener_store
from utils.panel_auditorias_graficos import grafico_lineas

nps_sistemas_bp = Blueprint("nps_sistemas", __name__)
logger = logging.getLogger(__name__)

FILTROS_ESTADO = {
    "pendiente": "Por contactar", "fuera_plazo": "Fuera de plazo", "no_contesto": "Sin respuesta",
    "contactado": "Contactados", "resuelto": "Resueltos", "todos": "Todos",
}
# Plazo para contactar a un detractor desde que respondió (buena práctica: 24–48 h).
PLAZO_HORAS = 48
# Pestañas de la herramienta: Resumen → Seguimiento (ciclo interno) → Voz del usuario (ciclo externo) → Informes.
SECCIONES = {
    "resumen": ("Resumen", "nps_sistemas.index"),
    "seguimiento": ("Seguimiento de detractores", "nps_sistemas.detractores"),
    "voz": ("Voz del usuario", "nps_sistemas.comentarios"),
    "informes": ("Informes", "nps_sistemas.informes"),
}
MAX_NOTA = 500
MAX_POR = 80
MAX_SELECCION = 500
COOKIE_POR = "nps_por"
DIAS_COOKIE_POR = 180

MAX_CRITERIO = 8000
# Tonos medios: se leen tanto sobre el fondo oscuro de la consola como en el PDF blanco del informe.
COLORES_SISTEMAS = {
    "compinche": "#3b8fe0", "paripe": "#f0803c", "ready4drive": "#3fb950", "veho": "#c06ee0",
    "shipt": "#e8508a", "zifty": "#7b8ff5", "chispita": "#1fb5c9", "thunder": "#9aa5b1",
}

# Modo prueba: seguimiento, criterios e informes viven solo en la memoria del proceso; nunca tocan Supabase.
STORE_PRUEBA = MemoriaNpsStore()
STORE_INFORMES_PRUEBA = MemoriaNpsInformeStore()
STORE_SUGERENCIAS_PRUEBA = nps_sugerencias.MemoriaNpsSugerenciasStore()

# Pestañas de Comentarios: los grupos de puntaje y, aparte, las sugerencias (de cualquier puntaje).
PESTANAS_COMENTARIOS = dict(nps_comentarios.GRUPOS_PUNTAJE, sugerencia="Sugerencias")


def _store_informes(prueba):
    if prueba:
        return STORE_INFORMES_PRUEBA, ""
    try:
        return obtener_store_informes(), ""
    except NpsInformeConfigError as exc:
        return None, str(exc)


def _store_sugerencias(prueba):
    if prueba:
        return STORE_SUGERENCIAS_PRUEBA, ""
    try:
        return nps_sugerencias.obtener_store(), ""
    except nps_sugerencias.NpsSugerenciasConfigError as exc:
        return None, str(exc)


def _store(prueba):
    if prueba:
        return STORE_PRUEBA, ""
    try:
        return obtener_store(), ""
    except NpsConfigError as exc:
        return None, str(exc)


def _filtros(fuente, prefijo=""):
    """Periodo y sistemas elegidos (ver utils/nps_periodo.py), más la semana y el estado de detractores.

    `prefijo` («f_») se usa en los formularios POST que llevan los filtros de la vista como campos ocultos.
    """
    filtros = nps_periodo.leer(fuente, prefijo)
    estado = fuente.get(f"{prefijo}estado") or "pendiente"
    try:
        semana = date.fromisoformat(fuente.get(f"{prefijo}semana") or "")
    except ValueError:
        semana = None
    if semana and not (nps_periodo._lunes(filtros["desde"]) <= semana <= filtros["hasta"]):
        semana = None
    filtros.update(
        estado=estado if estado in FILTROS_ESTADO else "pendiente",
        semana=semana,
        prueba=fuente.get("prueba") == "1",
    )
    return filtros


def _params_vista(filtros, **cambios):
    params = dict(nps_periodo.params(filtros), estado=filtros["estado"])
    if filtros["semana"]:
        params["semana"] = filtros["semana"].isoformat()
    if filtros["prueba"]:
        params["prueba"] = "1"
    params.update(cambios)
    return {k: v for k, v in params.items() if v not in (None, "")}


def _url_vista(filtros, ancla=""):
    """Pestaña de Seguimiento con los mismos filtros (adonde vuelven los formularios de detractores)."""
    return url_for("nps_sistemas.detractores", **_params_vista(filtros)) + (f"#{ancla}" if ancla else "")


def _url_seccion(filtros, seccion):
    """Enlace a otra pestaña conservando el periodo, los sistemas y el Modo prueba."""
    params = nps_periodo.params(filtros)
    if filtros.get("prueba"):
        params["prueba"] = "1"
    return url_for(SECCIONES[seccion][1], **params)


def _grafico_semanas(tabla, etiquetas):
    """Gráfico de la tabla «NPS por semana»: una línea por sistema y la del total.

    Omite los puntos con menos respuestas que el mínimo confiable, que saltan demasiado.
    """
    def valores(celdas):
        return [c["nps_decimal"] if c["confiable"] else None for c in celdas]

    series = [
        {"clave": f["clave"], "nombre": f["nombre"], "valores": valores(f["celdas"]),
         "color": COLORES_SISTEMAS.get(f["clave"], "#495057")}
        for f in tabla["filas"] if not f["error"]
    ]
    series = [s for s in series if any(v is not None for v in s["valores"])]
    con_respuestas = sum(1 for f in tabla["filas"] if not f["error"] and f["rango"]["con_puntaje"])
    if con_respuestas > 1:  # con un solo sistema, el total sería la misma línea
        series.append({"clave": "total", "nombre": "Total", "valores": valores(tabla["total"]["celdas"]),
                       "color": "currentColor", "total": True})
    if not series:
        return None
    return grafico_lineas(etiquetas, series, y_min=-100, y_max=100)


def _contexto_periodo(filtros):
    """Variables que usa el selector de periodo y sistemas en las plantillas."""
    return {
        "atajos": nps_periodo.ATAJOS,
        "hoy_iso": nps_calculo.hoy().isoformat(),
        "max_dias": nps_periodo.MAX_DIAS,
        "etiqueta_periodo": nps_periodo.etiqueta(filtros["desde"], filtros["hasta"]),
        "etiqueta_sistemas": nps_periodo.etiqueta_sistemas(filtros),
        "sistemas": multiadmin_nps.SISTEMAS,
        "secciones": SECCIONES,
        "url_seccion": lambda seccion: _url_seccion(filtros, seccion),
    }


def _fecha(creado_ms):
    if creado_ms is None:
        return ""
    return datetime.fromtimestamp(creado_ms / 1000, nps_calculo.ZONA).strftime("%d/%m/%Y %H:%M")


def _detractores(por_sistema, lunes, filtros):
    filas = []
    for clave, datos in por_sistema.items():
        if clave not in filtros["sistemas"]:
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


def _detractores_con_seguimiento(por_sistema, lunes, filtros):
    """Detractores del periodo con su estado guardado, ya filtrados por estado.

    Devuelve (detractores, conteo_por_estado, avisos, error_store).
    """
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
    ahora_ms = _ahora_ms()
    for d in detractores:
        guardado = seguimientos.get((d["sistema"], d["id"])) or {}
        d["estado"] = guardado.get("estado") or "pendiente"
        d["nota"] = guardado.get("nota") or ""
        d["atendido_por"] = guardado.get("atendido_por") or ""
        d["actualizado"] = _fecha_generado(guardado["updated_at"]) if guardado.get("updated_at") else ""
        d["fecha"] = _fecha(d["creado_ms"])
        d["plazo"] = _plazo(d["creado_ms"], ahora_ms) if d["estado"] == "pendiente" else None
        d["ancla"] = _ancla(d["sistema"], d["id"])
    conteo_estados = {e: sum(1 for d in detractores if d["estado"] == e) for e in ESTADOS}
    conteo_estados["fuera_plazo"] = sum(1 for d in detractores if d["plazo"] and d["plazo"]["vencido"])
    if filtros["estado"] == "fuera_plazo":
        detractores = [d for d in detractores if d["plazo"] and d["plazo"]["vencido"]]
    elif filtros["estado"] != "todos":
        detractores = [d for d in detractores if d["estado"] == filtros["estado"]]
    return detractores, conteo_estados, avisos, error_store


def _ancla(sistema, respuesta_id):
    """Id HTML de la fila de un detractor (para volver a ella después de guardar)."""
    return "seg-" + re.sub(r"[^A-Za-z0-9_-]", "_", f"{sistema}-{respuesta_id}")


def _en_filtro(estado, filtro):
    return filtro == "todos" or estado == filtro or (filtro == "fuera_plazo" and estado == "pendiente")


def _ahora_ms():
    return int(datetime.now(nps_calculo.ZONA).timestamp() * 1000)


def _plazo(creado_ms, ahora_ms):
    """Cuánto falta (o cuánto se pasó) del plazo de PLAZO_HORAS para contactar al detractor."""
    horas = (ahora_ms - creado_ms) / 3_600_000
    restante = PLAZO_HORAS - horas
    if restante > 0:
        return {"vencido": False, "texto": f"Vence en {max(1, int(restante))} h"}
    pasado = -restante
    texto = f"hace {int(pasado)} h" if pasado < 48 else f"hace {int(pasado // 24)} días"
    return {"vencido": True, "texto": f"Fuera de plazo · {texto}"}


def _recortar(por_sistema, desde_ms, hasta_ms):
    """Mismo `por_sistema`, con solo las respuestas dentro del rango."""
    return {
        clave: dict(datos, respuestas=[
            r for r in datos.get("respuestas") or []
            if r.get("creado_ms") is not None and desde_ms <= r["creado_ms"] <= hasta_ms
        ])
        for clave, datos in por_sistema.items()
    }


def _pct(parte, total):
    return round(parte / total * 100, 1) if total else 0


def _variacion(actual, anterior):
    """Cambio en puntos; None si en alguno de los dos periodos hay muy pocas respuestas para comparar."""
    if actual["nps_decimal"] is None or anterior["nps_decimal"] is None:
        return None
    if not (actual["confiable"] and anterior["confiable"]):
        return None
    return round(actual["nps_decimal"] - anterior["nps_decimal"], 2)


def _fila_resumen(clave, nombre, actual, anterior, error=""):
    total = actual["con_puntaje"]
    return {
        "clave": clave,
        "nombre": nombre,
        "error": error,
        "actual": actual,
        "anterior": anterior,
        "variacion": _variacion(actual, anterior),
        "pct": {
            "promotores": _pct(actual["promotores"], total),
            "pasivos": _pct(actual["pasivos"], total),
            "detractores": _pct(actual["detractores"], total),
        },
    }


@nps_sistemas_bp.route("/nps-sistemas/", methods=["GET"])
def index():
    """Resumen: NPS del periodo frente al anterior, reparto por sistema y tendencia semanal."""
    filtros = _filtros(request.args)
    desde_ant, hasta_ant = nps_periodo.periodo_anterior(filtros["desde"], filtros["hasta"])
    rango_actual = nps_periodo.rango_ms(filtros["desde"], filtros["hasta"])
    rango_anterior = nps_periodo.rango_ms(desde_ant, hasta_ant)
    # Una sola consulta por sistema que cubre los dos periodos; luego se separan aquí.
    completo = multiadmin_nps.listar_todos(rango_anterior[0], rango_actual[1], claves=filtros["sistemas"])
    por_sistema = _recortar(completo, *rango_actual)
    previo = _recortar(completo, *rango_anterior)

    lunes = nps_periodo.lunes_del_rango(filtros["desde"], filtros["hasta"])
    tabla = nps_calculo.tabla(por_sistema, lunes, multiadmin_nps.NOMBRES)
    grafico = _grafico_semanas(tabla, [nps_calculo.etiqueta_semana(l) for l in lunes])

    filas = [
        _fila_resumen(f["clave"], f["nombre"], f["rango"], nps_calculo.resumen(previo[f["clave"]]["respuestas"]), f["error"])
        for f in tabla["filas"]
    ]
    todas_previas = [r for datos in previo.values() for r in datos["respuestas"]]
    total = _fila_resumen("total", "Total", tabla["total"]["rango"], nps_calculo.resumen(todas_previas))

    # Para el aviso de Seguimiento: todos los detractores del periodo, sin filtro de semana ni de estado.
    detractores_todos, conteo_estados, avisos, error_store = _detractores_con_seguimiento(
        por_sistema, lunes, dict(filtros, semana=None, estado="todos")
    )
    pendientes_por_sistema = {}
    for d in detractores_todos:
        if d["estado"] == "pendiente":
            pendientes_por_sistema[d["sistema"]] = pendientes_por_sistema.get(d["sistema"], 0) + 1

    return render_template(
        "nps_sistemas.html",
        seccion="resumen",
        filtros=filtros,
        lunes=lunes,
        semanas_etiquetas=[nps_calculo.etiqueta_semana(l) for l in lunes],
        grafico=grafico,
        semana_parcial=[nps_periodo.es_semana_parcial(l, filtros["desde"], filtros["hasta"]) for l in lunes],
        **_contexto_periodo(filtros),
        etiqueta_anterior=nps_periodo.etiqueta(desde_ant, hasta_ant),
        tabla=tabla,
        filas=filas,
        total=total,
        pendientes_por_sistema=pendientes_por_sistema,
        conteo_estados=conteo_estados,
        error_store=error_store,
        avisos=avisos,
        plazo_horas=PLAZO_HORAS,
        minimo_confiable=nps_calculo.MINIMO_CONFIABLE,
    )


@nps_sistemas_bp.route("/nps-sistemas/detractores", methods=["GET"])
def detractores():
    """Seguimiento (ciclo interno): contactar a cada detractor dentro del plazo y cerrar el caso."""
    filtros = _filtros(request.args)
    lunes = nps_periodo.lunes_del_rango(filtros["desde"], filtros["hasta"])
    por_sistema = multiadmin_nps.listar_todos(
        *nps_periodo.rango_ms(filtros["desde"], filtros["hasta"]), claves=filtros["sistemas"]
    )
    detractores, conteo_estados, avisos, error_store = _detractores_con_seguimiento(por_sistema, lunes, filtros)
    errores = [(multiadmin_nps.NOMBRES[c], d["error"]) for c, d in por_sistema.items() if d.get("error")]
    return render_template(
        "nps_seguimiento.html",
        seccion="seguimiento",
        filtros=filtros,
        lunes=lunes,
        semanas_etiquetas=[nps_calculo.etiqueta_semana(l) for l in lunes],
        **_contexto_periodo(filtros),
        detractores=detractores,
        conteo_estados=conteo_estados,
        estados=ESTADOS,
        filtros_estado=FILTROS_ESTADO,
        errores=errores,
        error_store=error_store,
        avisos=avisos,
        plazo_horas=PLAZO_HORAS,
        atendido_por_defecto=request.cookies.get(COOKIE_POR, "")[:MAX_POR],
        params_estado=lambda estado: _params_vista(filtros, estado=estado),
    )


@nps_sistemas_bp.route("/nps-sistemas/informes", methods=["GET"])
def informes():
    """Informes: el informe ejecutivo con IA para dirección y su criterio."""
    filtros = _filtros(request.args)
    store_inf, error_store_informes = _store_informes(filtros["prueba"])
    lista = []
    if store_inf:
        try:
            lista = store_inf.listar_informes()
        except NpsInformeError as exc:
            error_store_informes = str(exc)
    return render_template(
        "nps_informes.html",
        seccion="informes",
        filtros=filtros,
        **_contexto_periodo(filtros),
        informes=lista,
        error_store_informes=error_store_informes,
        periodos_informe={t: nps_informe.periodos_disponibles(t) for t in nps_informe.TIPOS_FIJOS},
        tipos_informe=nps_informe.TIPOS,
        ia_activa=nps_ia.config()["activa"],
        fecha_generado=_fecha_generado,
        atendido_por_defecto=request.cookies.get(COOKIE_POR, "")[:MAX_POR],
    )


@nps_sistemas_bp.route("/nps-sistemas/seguimiento", methods=["POST"])
def guardar_seguimiento():
    form = request.form
    filtros = _filtros(form, prefijo="f_")
    sistema = form.get("sistema") or ""
    respuesta_id = (form.get("respuesta_id") or "").strip()
    estado = form.get("estado") or ""
    en_linea = request.headers.get("X-Requested-With") == "fetch"

    def fallo(mensaje):
        if en_linea:
            return jsonify(ok=False, mensaje=mensaje), 400
        flash(mensaje, "warning")
        return redirect(_url_vista(filtros, ancla=form.get("ancla") or "detractores"))

    if sistema not in multiadmin_nps.NOMBRES or not respuesta_id or estado not in ESTADOS:
        return fallo("No se pudo guardar: el detractor o el estado no son válidos.")

    store, error_store = _store(filtros["prueba"])
    if not store:
        return fallo(f"{error_store} Usa el Modo prueba para probar sin guardar.")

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
        return fallo(str(exc))

    nombre = datos["nombre"] or datos["telefono"] or "el detractor"
    sufijo = " (Modo prueba, no se guardó en Supabase)" if filtros["prueba"] else ""
    mensaje = f"Seguimiento de {nombre} guardado como «{ESTADOS[estado]}»{sufijo}."
    if en_linea:
        respuesta = jsonify(ok=True, mensaje=mensaje, estado=estado, estado_texto=ESTADOS[estado],
                            sigue_en_lista=_en_filtro(estado, filtros["estado"]),
                            actualizado=datetime.now(nps_calculo.ZONA).strftime("%d/%m/%Y %H:%M"))
    else:
        flash(mensaje, "success")
        # Vuelve a la misma fila; si ya no entra en el filtro, a la siguiente de la lista.
        ancla = form.get("ancla") if _en_filtro(estado, filtros["estado"]) else form.get("siguiente")
        respuesta = redirect(_url_vista(filtros, ancla=ancla or "detractores"))
    return _recordar_por(respuesta, atendido_por)


def _datos_detractor(d):
    """Datos fijos de la respuesta que se copian a la fila de seguimiento al guardarla."""
    return {
        "nombre": (d.get("nombre") or "")[:200],
        "telefono": (d.get("telefono") or "")[:40],
        "puntaje": d.get("puntaje"),
        "comentario": (d.get("comentario") or "")[:2000],
        "respondido_en": datetime.fromtimestamp(d["creado_ms"] / 1000, nps_calculo.ZONA).isoformat(),
    }


@nps_sistemas_bp.route("/nps-sistemas/seguimiento/varios", methods=["POST"])
def guardar_seguimiento_varios():
    """Aplica el mismo estado (y, si se escriben, responsable y nota) a todos los detractores marcados."""
    form = request.form
    filtros = _filtros(form, prefijo="f_")
    volver = redirect(_url_vista(filtros, ancla="detractores"))
    estado = form.get("estado") or ""
    claves = []
    for valor in form.getlist("seleccion")[:MAX_SELECCION]:
        sistema, _, respuesta_id = valor.partition("|")
        if sistema in multiadmin_nps.NOMBRES and respuesta_id and (sistema, respuesta_id) not in claves:
            claves.append((sistema, respuesta_id))
    if estado not in ESTADOS:
        flash("Elige el estado que quieres aplicar a los seleccionados.", "warning")
        return volver
    if not claves:
        flash("Marca al menos un detractor de la lista.", "warning")
        return volver

    store, error_store = _store(filtros["prueba"])
    if not store:
        flash(f"{error_store} Usa el Modo prueba para probar sin guardar.", "warning")
        return volver

    # Los datos salen del periodo consultado en el servidor, no del formulario.
    lunes = nps_periodo.lunes_del_rango(filtros["desde"], filtros["hasta"])
    por_sistema = multiadmin_nps.listar_todos(
        *nps_periodo.rango_ms(filtros["desde"], filtros["hasta"]), claves=filtros["sistemas"]
    )
    detractores, _, avisos, _ = _detractores_con_seguimiento(por_sistema, lunes, dict(filtros, estado="todos", semana=None))
    if avisos:
        flash(f"No se guardó: {avisos[0]}", "warning")
        return volver
    por_clave = {(d["sistema"], d["id"]): d for d in detractores}

    atendido_por = (form.get("atendido_por") or "").strip()[:MAX_POR]
    nota_nueva = (form.get("nota") or "").strip()
    guardados = sin_cambio = no_encontrados = 0
    for clave in claves:
        d = por_clave.get(clave)
        if not d:
            no_encontrados += 1
            continue
        if d["estado"] == estado and not nota_nueva and atendido_por in ("", d["atendido_por"]):
            sin_cambio += 1
            continue
        nota = "\n".join(t for t in (d["nota"], nota_nueva) if t)[:MAX_NOTA]
        datos = dict(_datos_detractor(d), estado=estado, nota=nota, atendido_por=atendido_por or d["atendido_por"])
        try:
            store.guardar(d["sistema"], d["id"], datos)
        except NpsError as exc:
            logger.warning("No se pudo guardar el seguimiento masivo de NPS: %s", exc)
            flash(f"Se guardaron {guardados} y luego falló: {exc}", "warning")
            return _recordar_por(volver, atendido_por)
        guardados += 1

    sufijo = " (Modo prueba, no se guardó en Supabase)" if filtros["prueba"] else ""
    partes = [f"{guardados} caso{'s' if guardados != 1 else ''} guardado{'s' if guardados != 1 else ''} "
              f"como «{ESTADOS[estado]}»"]
    if sin_cambio:
        partes.append(f"{sin_cambio} ya estaba{'n' if sin_cambio != 1 else ''} así")
    if no_encontrados:
        partes.append(f"{no_encontrados} no está{'n' if no_encontrados != 1 else ''} en el periodo")
    flash(f"{', '.join(partes)}{sufijo}.", "success" if guardados or sin_cambio else "warning")
    return _recordar_por(volver, atendido_por)


@nps_sistemas_bp.route("/nps-sistemas/detractores/llamadas", methods=["POST"])
def importar_llamadas():
    """Carga el CSV de la hoja de llamadas: cada teléfono llamado pasa a «Contactado» o «Sin respuesta»."""
    filtros = _filtros(request.form, prefijo="f_")
    archivo = request.files.get("archivo")
    try:
        filas = nps_llamadas.leer_csv(archivo.read() if archivo else b"")
    except nps_llamadas.LlamadasError as exc:
        flash(str(exc), "warning")
        return redirect(_url_vista(filtros, ancla="llamadas"))

    store, error_store = _store(filtros["prueba"])
    if not store:
        flash(f"{error_store} Usa el Modo prueba para probar sin guardar.", "warning")
        return redirect(_url_vista(filtros, ancla="llamadas"))

    # Se busca según las fechas de la hoja y en todos los sistemas, no en el periodo que se ve en pantalla:
    # los resultados suelen cargarse días después de armar la lista.
    desde, hasta = nps_llamadas.rango_busqueda(filas, nps_calculo.hoy(), nps_periodo.MAX_DIAS)
    todos_sistemas = [c for c, _ in multiadmin_nps.SISTEMAS]
    por_sistema = multiadmin_nps.listar_todos(*nps_periodo.rango_ms(desde, hasta))
    busqueda = dict(filtros, desde=desde, hasta=hasta, sistemas=todos_sistemas, estado="todos", semana=None)
    detractores, _, avisos, _ = _detractores_con_seguimiento(
        por_sistema, nps_periodo.lunes_del_rango(desde, hasta), busqueda
    )
    if avisos:
        flash(f"No se importó: {avisos[0]}", "warning")
        return redirect(_url_vista(filtros, ancla="llamadas"))
    fallidos = [multiadmin_nps.NOMBRES[c] for c, datos in por_sistema.items() if datos.get("error")]

    resultado = nps_llamadas.cruzar(filas, detractores, multiadmin_nps.NOMBRES, MAX_NOTA, MAX_POR)
    guardados = {"contactado": 0, "no_contesto": 0, "notas": 0}
    for d, cambio in resultado["cambios"]:
        datos = dict(cambio, **_datos_detractor(d))
        if not datos["atendido_por"]:
            datos["atendido_por"] = d.get("atendido_por") or ""
        try:
            store.guardar(d["sistema"], d["id"], datos)
        except NpsError as exc:
            logger.warning("No se pudo guardar el resultado de una llamada de NPS: %s", exc)
            flash(f"Se guardaron {sum(guardados.values())} y luego falló: {exc}", "warning")
            return redirect(_url_vista(filtros, ancla="llamadas"))
        guardados["notas" if (d["sistema"], d["id"]) in resultado["solo_nota"] else cambio["estado"]] += 1

    partes = [f"{guardados['contactado']} contactado{'s' if guardados['contactado'] != 1 else ''}",
              f"{guardados['no_contesto']} sin respuesta"]
    if guardados["notas"]:
        partes.append(f"{guardados['notas']} con la nota completada con lo que dijo el usuario")
    if resultado["ya_estaban"]:
        partes.append(f"{resultado['ya_estaban']} ya estaban al día")
    if resultado["sin_llamar"]:
        partes.append(f"{resultado['sin_llamar']} filas aún sin llamar")
    sufijo = " (Modo prueba, no se guardó en Supabase)" if filtros["prueba"] else ""
    flash(f"Llamadas importadas: {', '.join(partes)}{sufijo}. Se buscaron los detractores del "
          f"{desde.strftime('%d/%m/%Y')} al {hasta.strftime('%d/%m/%Y')} en todos los sistemas.", "success")
    no_encontrados = resultado["no_encontrados"]
    if no_encontrados:
        muestra = ", ".join(no_encontrados[:8]) + (" …" if len(no_encontrados) > 8 else "")
        flash(f"{len(no_encontrados)} teléfono{'s' if len(no_encontrados) != 1 else ''} de la hoja no "
              f"{'aparecen' if len(no_encontrados) != 1 else 'aparece'} entre los detractores del "
              f"{desde.strftime('%d/%m/%Y')} al {hasta.strftime('%d/%m/%Y')}: {muestra}.", "warning")
    if fallidos:
        flash(f"No se pudo consultar {', '.join(fallidos)}: sus llamadas no se cruzaron. Vuelve a cargar el CSV "
              "más tarde (no duplica nada).", "warning")
    return redirect(_url_vista(filtros, ancla="detractores"))


# ---------------------------------------------------------------------------
# Criterio de la IA
# ---------------------------------------------------------------------------


def _prueba_form():
    return (request.form.get("prueba") or request.args.get("prueba")) == "1"


def _con_prueba(prueba):
    return {"prueba": "1"} if prueba else {}


def _recordar_por(respuesta, valor):
    if valor:
        respuesta.set_cookie(COOKIE_POR, valor, max_age=DIAS_COOKIE_POR * 86400, samesite="Lax")
    return respuesta


def _criterio_vigente(store):
    """(texto, versión) del criterio activo, o el criterio base del código (versión None)."""
    activo = store.criterio_activo() if store else None
    if activo:
        return activo["texto"], activo["version"]
    return nps_informe.CRITERIO_BASE, None


@nps_sistemas_bp.route("/nps-sistemas/criterio", methods=["GET"])
def criterio():
    prueba = request.args.get("prueba") == "1"
    store, error_store = _store_informes(prueba)
    versiones, texto, version = [], nps_informe.CRITERIO_BASE, None
    if store:
        try:
            texto, version = _criterio_vigente(store)
            versiones = store.versiones_criterio()
        except NpsInformeError as exc:
            error_store = str(exc)
    return render_template(
        "nps_criterio.html",
        prueba=prueba,
        texto=texto,
        version=version,
        versiones=versiones,
        error_store=error_store,
        max_criterio=MAX_CRITERIO,
        por_defecto=request.cookies.get(COOKIE_POR, "")[:MAX_POR],
        fecha=_fecha_generado,
    )


@nps_sistemas_bp.route("/nps-sistemas/criterio", methods=["POST"])
def guardar_criterio():
    prueba = _prueba_form()
    destino = url_for("nps_sistemas.criterio", **_con_prueba(prueba))
    texto = (request.form.get("texto") or "").strip()
    creado_por = (request.form.get("creado_por") or "").strip()[:MAX_POR]
    if not texto:
        flash("Escribe el criterio antes de guardarlo.", "warning")
        return redirect(destino)
    if len(texto) > MAX_CRITERIO:
        flash(f"El criterio no puede superar los {MAX_CRITERIO} caracteres.", "warning")
        return redirect(destino)
    store, error_store = _store_informes(prueba)
    if not store:
        flash(f"{error_store} Usa el Modo prueba para probar sin guardar.", "warning")
        return redirect(destino)
    try:
        fila = store.guardar_criterio(texto, creado_por)
    except NpsInformeError as exc:
        flash(str(exc), "warning")
        return redirect(destino)
    flash(f"Criterio guardado como versión {fila['version']} y activado.", "success")
    return _recordar_por(redirect(destino), creado_por)


@nps_sistemas_bp.route("/nps-sistemas/criterio/<int:version>/activar", methods=["POST"])
def activar_criterio(version):
    prueba = _prueba_form()
    destino = url_for("nps_sistemas.criterio", **_con_prueba(prueba))
    store, error_store = _store_informes(prueba)
    if not store:
        flash(error_store, "warning")
        return redirect(destino)
    try:
        fila = store.activar_criterio(version)
    except NpsInformeError as exc:
        flash(str(exc), "warning")
        return redirect(destino)
    if fila:
        flash(f"Versión {version} activada.", "success")
    else:
        flash("Esa versión del criterio no existe.", "warning")
    return redirect(destino)


# ---------------------------------------------------------------------------
# Informe ejecutivo
# ---------------------------------------------------------------------------


def _volver_informes(prueba, mensaje):
    flash(mensaje, "warning")
    return redirect(url_for("nps_sistemas.informes", **_con_prueba(prueba)))


@nps_sistemas_bp.route("/nps-sistemas/informes", methods=["POST"])
def generar_informe():
    prueba = _prueba_form()
    tipo = request.form.get("tipo") or ""
    creado_por = (request.form.get("creado_por") or "").strip()[:MAX_POR]
    if tipo not in nps_informe.TIPOS:
        return _volver_informes(prueba, "Elige si el informe es semanal, mensual o personalizado.")
    # Los sistemas (y, si es personalizado, el rango) vienen con el prefijo «inf_».
    elegido = nps_periodo.leer(request.form, prefijo="inf_")
    if tipo == "personalizado":
        if not (request.form.get("inf_desde") and request.form.get("inf_hasta")):
            return _volver_informes(prueba, "Elige las fechas Desde y Hasta del informe personalizado.")
        periodo = {
            "inicio": elegido["desde"],
            "fin": elegido["hasta"],
            "etiqueta": nps_informe.etiqueta(tipo, elegido["desde"], elegido["hasta"]),
        }
    else:
        disponibles = {p["inicio"].isoformat(): p for p in nps_informe.periodos_disponibles(tipo)}
        periodo = disponibles.get(request.form.get(f"periodo_{tipo}") or "")
    if not periodo:
        return _volver_informes(prueba, "Elige un periodo válido para el informe.")

    store, error_store = _store_informes(prueba)
    if not store:
        return _volver_informes(prueba, f"{error_store} Usa el Modo prueba para generar sin guardar.")

    inicio = periodo["inicio"]
    por_sistema = multiadmin_nps.listar_todos(
        *nps_informe.rango_total_ms(tipo, inicio, periodo["fin"]), claves=elegido["sistemas"]
    )
    if all(d["error"] for d in por_sistema.values()):
        primero = next(iter(por_sistema.values()))["error"]
        return _volver_informes(prueba, f"No se pudo leer el NPS de ningún sistema: {primero}")

    try:
        criterio_texto, criterio_version = _criterio_vigente(store)
    except NpsInformeError as exc:
        return _volver_informes(prueba, str(exc))
    datos = nps_informe.construir_datos(tipo, inicio, por_sistema, multiadmin_nps.NOMBRES, fin=periodo["fin"])
    datos["sistemas_elegidos"] = None if elegido["todos"] else list(elegido["sistemas"])
    comentarios = nps_informe.seleccionar_comentarios(
        por_sistema, *nps_informe.rango_ms(inicio, periodo["fin"]), multiadmin_nps.NOMBRES
    )
    datos["comentarios_enviados"] = len(comentarios)
    prompt = nps_informe.construir_prompt(criterio_texto, datos, comentarios)
    # El anexo se guarda con el informe (no va a la IA): así el informe se ve igual al reabrirlo.
    datos["anexo_respuestas"] = nps_comentarios.anexo_por_sistema(
        por_sistema, *nps_informe.rango_ms(inicio, periodo["fin"]), multiadmin_nps.NOMBRES
    )
    try:
        crudo, modelo = nps_ia.generar_json(prompt, nps_informe.SISTEMA_IA)
    except nps_ia.IAError as exc:
        logger.warning("Falló la IA del informe de NPS: %s", exc)
        return _volver_informes(prueba, f"No se generó el informe: {exc}")
    analisis = nps_informe.validar_analisis(crudo, set(multiadmin_nps.NOMBRES))

    try:
        informe = store.guardar_informe({
            "tipo": tipo,
            "periodo_inicio": inicio.isoformat(),
            "periodo_fin": periodo["fin"].isoformat(),
            "etiqueta": periodo["etiqueta"],
            "criterio_version": criterio_version,
            "modelo": modelo,
            "datos": datos,
            "analisis": analisis,
            "creado_por": creado_por,
        })
    except NpsInformeError as exc:
        return _volver_informes(prueba, str(exc))

    destino = url_for("nps_sistemas.ver_informe", informe_id=informe["id"], **_con_prueba(prueba))
    return _recordar_por(redirect(destino), creado_por)


def _fecha_generado(valor):
    try:
        momento = datetime.fromisoformat(str(valor).replace("Z", "+00:00"))
    except ValueError:
        return ""
    return momento.astimezone(nps_calculo.ZONA).strftime("%d/%m/%Y %H:%M")


def _valores_confiables(sistema):
    """NPS de la tendencia, sin los puntos con menos respuestas que el mínimo confiable (saltan demasiado)."""
    conteos = sistema.get("tendencia_respuestas") or []
    return [
        v if i < len(conteos) and conteos[i] >= nps_calculo.MINIMO_CONFIABLE else None
        for i, v in enumerate(sistema.get("tendencia") or [])
    ]


def _grafico_tendencia(datos):
    series = []
    for s in datos.get("sistemas") or []:
        valores = _valores_confiables(s)
        if any(v is not None for v in valores):
            series.append({"clave": s["clave"], "nombre": s["nombre"], "valores": valores,
                           "color": COLORES_SISTEMAS.get(s["clave"], "#495057")})
    if not series:
        return None
    return grafico_lineas(datos.get("etiquetas_tendencia") or [], series, y_min=-100, y_max=100)


@nps_sistemas_bp.route("/nps-sistemas/informes/<informe_id>", methods=["GET"])
def ver_informe(informe_id):
    from tools.auditoria_chats import _logo_informe

    prueba = request.args.get("prueba") == "1"
    store, _ = _store_informes(prueba)
    if not store:
        abort(404)
    try:
        informe = store.obtener_informe(informe_id)
    except NpsInformeError:
        informe = None
    if not informe:
        abort(404)
    datos = informe.get("datos") or {}
    analisis = informe.get("analisis") or {}
    return render_template(
        "nps_informe.html",
        informe=informe,
        datos=datos,
        analisis=analisis,
        lectura={s["clave"]: s for s in analisis.get("sistemas") or []},
        nombres=multiadmin_nps.NOMBRES,
        tipos=nps_informe.TIPOS,
        estados_sistema=nps_informe.ESTADOS_SISTEMA,
        niveles=nps_informe.NIVELES_RIESGO,
        grafico=_grafico_tendencia(datos),
        generado=_fecha_generado(informe.get("created_at")),
        logo=_logo_informe(),
        prueba=prueba,
        minimo_confiable=nps_calculo.MINIMO_CONFIABLE,
    )


# ---------------------------------------------------------------------------
# Comentarios
# ---------------------------------------------------------------------------


def _filtros_comentarios(args):
    base = _filtros(args)
    tipo = args.get("tipo") or nps_comentarios.TIPO_DEFECTO
    sug_estado = args.get("sug_estado") or "nueva"
    return dict(
        base,
        tipo=tipo if tipo in PESTANAS_COMENTARIOS else nps_comentarios.TIPO_DEFECTO,
        sug_estado=sug_estado if sug_estado in nps_sugerencias.FILTROS_ESTADO else "nueva",
        q=(args.get("q") or "").strip()[:100],
    )


def _comentarios_filtrados(filtros):
    """Comentarios de la pestaña elegida con su revisión de sugerencia.

    Devuelve (lunes, por_sistema, filas de la pestaña, contador de cada pestaña, aviso del almacén). Cada fila
    trae `sugerencia` (detectada o marcada a mano), `revision` (lo guardado) y `sug_estado`.
    """
    lunes = nps_periodo.lunes_del_rango(filtros["desde"], filtros["hasta"])
    por_sistema = multiadmin_nps.listar_todos(
        *nps_periodo.rango_ms(filtros["desde"], filtros["hasta"]), claves=filtros["sistemas"]
    )
    filas = nps_comentarios.con_comentario(por_sistema, multiadmin_nps.NOMBRES)
    semana = filtros["semana"] if filtros["semana"] in lunes else None
    con_filtros = nps_comentarios.filtrar(filas, "", semana, "todos", filtros["q"])

    revisiones, aviso = {}, ""
    store, error_store = _store_sugerencias(filtros["prueba"])
    if store and con_filtros:
        try:
            revisiones = store.sugerencias([(f["sistema"], f["id"]) for f in con_filtros if f["id"]])
        except nps_sugerencias.NpsSugerenciasError as exc:
            aviso = str(exc)
    elif not store:
        aviso = error_store
    for f in con_filtros:
        revision = revisiones.get((f["sistema"], f["id"]))
        f["revision"] = revision or {}
        f["sugerencia"] = bool(revision) or nps_sugerencias.es_sugerencia(f["comentario"])
        f["sug_estado"] = nps_sugerencias.estado_de(revision)

    sugerencias = [f for f in con_filtros if f["sugerencia"]]
    conteo = dict(nps_comentarios.conteo_por_grupo(con_filtros),
                  sugerencia=sum(1 for f in sugerencias if f["sug_estado"] == "nueva"))
    conteo_estados = {e: sum(1 for f in sugerencias if f["sug_estado"] == e) for e in nps_sugerencias.ESTADOS}
    if filtros["tipo"] == "sugerencia":
        filtradas = [f for f in sugerencias if filtros["sug_estado"] in ("todas", f["sug_estado"])]
    else:
        filtradas = [f for f in con_filtros if f["grupo"] == filtros["tipo"]]
    return lunes, por_sistema, filtradas, conteo, conteo_estados, aviso


def _params_comentarios(filtros, **cambios):
    params = dict(nps_periodo.params(filtros), tipo=filtros["tipo"])
    if filtros["tipo"] == "sugerencia" and filtros["sug_estado"] != "nueva":
        params["sug_estado"] = filtros["sug_estado"]
    if filtros["semana"]:
        params["semana"] = filtros["semana"].isoformat()
    if filtros["q"]:
        params["q"] = filtros["q"]
    if filtros["prueba"]:
        params["prueba"] = "1"
    params.update(cambios)
    return {k: v for k, v in params.items() if v not in (None, "")}


@nps_sistemas_bp.route("/nps-sistemas/comentarios", methods=["GET"])
def comentarios():
    filtros = _filtros_comentarios(request.args)
    lunes, por_sistema, filtradas, conteo_grupos, conteo_sug, aviso_sug = _comentarios_filtrados(filtros)
    pagina_filas, pagina, total_paginas = nps_comentarios.paginar(filtradas, request.args.get("pagina"))
    volver = url_for("nps_sistemas.comentarios", **_params_comentarios(filtros, pagina=pagina if pagina > 1 else None))
    return render_template(
        "nps_comentarios.html",
        filtros=filtros,
        lunes=lunes,
        semanas_etiquetas=[nps_calculo.etiqueta_semana(l) for l in lunes],
        resumen=nps_comentarios.resumen_por_sistema(por_sistema, multiadmin_nps.NOMBRES),
        filas=pagina_filas,
        total=len(filtradas),
        pagina=pagina,
        total_paginas=total_paginas,
        grupos_puntaje=PESTANAS_COMENTARIOS,
        conteo_grupos=conteo_grupos,
        conteo_sug=conteo_sug,
        aviso_sug=aviso_sug,
        sug_estados=nps_sugerencias.ESTADOS,
        sug_filtros=nps_sugerencias.FILTROS_ESTADO,
        destinos=nps_sugerencias.DESTINOS,
        volver=volver,
        revisado_por_defecto=request.cookies.get(COOKIE_POR, "")[:MAX_POR],
        categorias=nps_comentarios.CATEGORIAS,
        params_comentarios=lambda **cambios: _params_comentarios(filtros, **cambios),
        **_contexto_periodo(filtros),
        url_comentarios=lambda **cambios: url_for("nps_sistemas.comentarios", **_params_comentarios(filtros, **cambios)),
        url_csv=url_for("nps_sistemas.comentarios_csv", **_params_comentarios(filtros)),
    )


@nps_sistemas_bp.route("/nps-sistemas/comentarios.csv", methods=["GET"])
def comentarios_csv():
    filtros = _filtros_comentarios(request.args)
    _, _, filtradas, _, _, _ = _comentarios_filtrados(filtros)
    salida = io.StringIO()
    escritor = csv.writer(salida)
    escritor.writerow(["Sistema", "Puntaje", "Tipo", "Comentario", "Nombre", "Teléfono", "Fecha"])
    for f in filtradas:
        puntaje = "" if f["puntaje"] is None else int(f["puntaje"])
        escritor.writerow([f["sistema_nombre"], puntaje, nps_comentarios.CATEGORIAS.get(f["categoria"], ""),
                           f["comentario"], f["nombre"], f["telefono"], f["fecha"]])
    sufijo = {"bajo": "puntaje-bajo", "alto": "puntaje-alto", "sugerencia": "sugerencias"}[filtros["tipo"]]
    nombre = f"comentarios-nps-{sufijo}-{nps_calculo.hoy().isoformat()}.csv"
    return Response(
        "\ufeff" + salida.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


# ---------------------------------------------------------------------------
# Detractores a Google Sheets (vía Usuarios a Sheets)
# ---------------------------------------------------------------------------


def _filas_para_sheets(detractores, resolver_regiones=None):
    """Filas con las columnas de Usuarios a Sheets; el puntaje y el comentario van en la Nota."""
    from tools.usuarios_a_sheets import construir_link_perfil, solo_digitos, timezone_desde_region

    filas, vistos = [], set()
    for d in detractores:  # ya vienen de la respuesta más reciente a la más antigua
        telefono = solo_digitos(d.get("telefono"))
        clave = (d["sistema"], telefono or d["id"])
        if clave in vistos:
            continue
        vistos.add(clave)
        puntaje = "—" if d.get("puntaje") is None else int(d["puntaje"])
        fecha = datetime.fromtimestamp(d["creado_ms"] / 1000, nps_calculo.ZONA).strftime("%d/%m")
        comentario = (d.get("comentario") or "").strip()
        nota = f"NPS {puntaje}/10 · {d['sistema_nombre']} · {fecha}: " + (f"«{comentario}»" if comentario else "sin comentario")
        region = d.get("region") or ""
        filas.append({
            "Nombre": d.get("nombre") or "",
            "Telefono": telefono,
            "Preferido": "",
            "Perfil": construir_link_perfil(telefono, sistema=d["sistema_nombre"].lower()),
            "Region": region,
            "TZ": timezone_desde_region(region),
            "Agente": "",
            "Contesto": False,
            "SMS": False,
            "Ticket": "",
            "Nota": nota,
            nps_llamadas.COLUMNA_COMENTARIOS: "",
        })
    # Regiones que la lista fija no reconoce: regiones aprendidas (Supabase) o IA.
    from tools.usuarios_a_sheets import aplicar_regiones_aprendidas

    tzs, _ = aplicar_regiones_aprendidas(
        [f["Region"] for f in filas], [f["TZ"] for f in filas], resolver_regiones
    )
    for fila, tz in zip(filas, tzs):
        fila["TZ"] = tz
    return filas, len(detractores) - len(filas)


@nps_sistemas_bp.route("/nps-sistemas/detractores/sheets", methods=["POST"])
def detractores_a_sheets():
    import pandas as pd

    from tools.usuarios_a_sheets import COLUMNAS_FINALES, mostrar_vista_previa_externa

    form = request.form
    filtros = _filtros(form, prefijo="f_")
    lunes = nps_periodo.lunes_del_rango(filtros["desde"], filtros["hasta"])
    por_sistema = multiadmin_nps.listar_todos(
        *nps_periodo.rango_ms(filtros["desde"], filtros["hasta"]), claves=filtros["sistemas"]
    )
    detractores, _, _, _ = _detractores_con_seguimiento(por_sistema, lunes, filtros)
    if not detractores:
        flash("No hay detractores con estos filtros para enviar a Google Sheets.", "warning")
        return redirect(_url_vista(filtros, ancla="detractores"))

    from utils.regiones_timezone import completar_regiones_desconocidas

    # Modo prueba no toca Supabase: solo la lista fija de regiones.
    filas, duplicados = _filas_para_sheets(
        detractores, resolver_regiones=None if filtros["prueba"] else completar_regiones_desconocidas
    )
    sistemas_en_lista = sorted({d["sistema"] for d in detractores})
    un_sistema = len(sistemas_en_lista) == 1
    nombre_sistema = multiadmin_nps.NOMBRES[sistemas_en_lista[0]] if un_sistema else "Varios sistemas"
    resumen = {
        "Origen": "Detractores de NPS por sistema",
        "Estado": FILTROS_ESTADO[filtros["estado"]],
        "Detractores": len(detractores),
        "Usuarios en la lista": len(filas),
        "Con comentario": sum(1 for d in detractores if (d.get("comentario") or "").strip()),
        "Sistemas": ", ".join(multiadmin_nps.NOMBRES[c] for c in sistemas_en_lista),
        "Duplicados eliminados": duplicados,
    }
    columnas_extra = [nps_llamadas.COLUMNA_COMENTARIOS]
    return mostrar_vista_previa_externa(
        pd.DataFrame(filas, columns=COLUMNAS_FINALES + columnas_extra),
        resumen,
        columnas_extra=columnas_extra,
        sistema=nombre_sistema.lower() if un_sistema else "",
        mensaje=f"{len(filas)} detractores listos. Revisa la vista previa y crea el Google Sheet para los agentes.",
        sistema_etiqueta="" if un_sistema else "Varios sistemas (NPS)",
        nombre_hoja_sugerido=f"Detractores NPS · {nombre_sistema} · {nps_calculo.hoy().strftime('%d-%m-%Y')}",
    )


# ---------------------------------------------------------------------------
# Sugerencias: revisión y escalado
# ---------------------------------------------------------------------------

MAX_RESUMEN = 300
SUG_PREFIJO_VOLVER = "/nps-sistemas/comentarios"


def _volver_seguro(valor):
    """Solo se vuelve a la página de comentarios (evita redirecciones a otros sitios)."""
    valor = str(valor or "")
    return valor if valor.startswith(SUG_PREFIJO_VOLVER) and "//" not in valor else url_for("nps_sistemas.comentarios")


@nps_sistemas_bp.route("/nps-sistemas/sugerencias", methods=["POST"])
def guardar_sugerencia():
    form = request.form
    prueba = form.get("prueba") == "1"
    volver = _volver_seguro(form.get("volver"))
    sistema = form.get("sistema") or ""
    respuesta_id = (form.get("respuesta_id") or "").strip()
    marcar = form.get("accion") == "marcar"
    estado = "nueva" if marcar else (form.get("estado") or "")
    escalar_gerencia = not marcar and form.get("escalar_gerencia") == "1"
    escalar_dev = not marcar and form.get("escalar_dev") == "1"
    if sistema not in multiadmin_nps.NOMBRES or not respuesta_id or estado not in nps_sugerencias.ESTADOS:
        flash("No se pudo guardar: la sugerencia o el estado no son válidos.", "warning")
        return redirect(volver)
    if estado == "escalada" and not (escalar_gerencia or escalar_dev):
        flash("Para escalar, marca Gerencia, Dev o ambos.", "warning")
        return redirect(volver)

    store, error_store = _store_sugerencias(prueba)
    if not store:
        flash(f"{error_store} Usa el Modo prueba para probar sin guardar.", "warning")
        return redirect(volver)

    revisado_por = (form.get("revisado_por") or "").strip()[:MAX_POR]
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
        "nombre": (form.get("nombre") or "")[:200],
        "telefono": (form.get("telefono") or "")[:40],
        "puntaje": puntaje,
        "comentario": (form.get("comentario") or "")[:2000],
        "respondido_en": datetime.fromtimestamp(respondido_ms / 1000, nps_calculo.ZONA).isoformat() if respondido_ms else None,
    }
    if marcar:
        datos["manual"] = True
    else:
        datos.update(
            escalar_gerencia=escalar_gerencia,
            escalar_dev=escalar_dev,
            resumen=(form.get("resumen") or "").strip()[:MAX_RESUMEN],
            nota=(form.get("nota") or "").strip()[:MAX_NOTA],
            revisado_por=revisado_por,
        )
    try:
        fila = store.guardar(sistema, respuesta_id, datos)
    except nps_sugerencias.NpsSugerenciasError as exc:
        logger.warning("No se pudo guardar la sugerencia de NPS: %s", exc)
        flash(str(exc), "warning")
        return redirect(volver)

    sufijo = " (Modo prueba, no se guardó en Supabase)" if prueba else ""
    if marcar:
        flash(f"Comentario marcado como sugerencia; ya aparece en la pestaña Sugerencias{sufijo}.", "success")
    else:
        destinos = [n for c, n in nps_sugerencias.DESTINOS.items() if fila.get(f"escalar_{c}")]
        detalle = f" a {' y '.join(destinos)}" if fila.get("estado") == "escalada" and destinos else ""
        flash(f"Sugerencia guardada como «{nps_sugerencias.ESTADOS[fila['estado']]}»{detalle}{sufijo}.", "success")
    return _recordar_por(redirect(volver), revisado_por)


def _fecha_iso_local(valor, formato="%d/%m/%Y"):
    try:
        momento = datetime.fromisoformat(str(valor).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=nps_calculo.ZONA)
    return momento.astimezone(nps_calculo.ZONA).strftime(formato)


def _escaladas(args):
    """(destino, periodo, filas) de las sugerencias escaladas a un destino en el rango de fechas de escalado."""
    destino = args.get("destino") if args.get("destino") in nps_sugerencias.DESTINOS else "gerencia"
    periodo = nps_periodo.leer(args)
    periodo["prueba"] = args.get("prueba") == "1"
    store, error_store = _store_sugerencias(periodo["prueba"])
    if not store:
        return destino, periodo, [], error_store
    desde_ms, hasta_ms = nps_periodo.rango_ms(periodo["desde"], periodo["hasta"])
    desde_iso = datetime.fromtimestamp(desde_ms / 1000, nps_calculo.ZONA).isoformat()
    hasta_iso = datetime.fromtimestamp(hasta_ms / 1000, nps_calculo.ZONA).isoformat()
    try:
        filas = store.escaladas(destino, desde_iso, hasta_iso)
    except nps_sugerencias.NpsSugerenciasError as exc:
        return destino, periodo, [], str(exc)
    filas = [f for f in filas if f.get("sistema") in periodo["sistemas"]]
    return destino, periodo, filas, ""


def _agrupar_escaladas(filas, destino):
    """Por sistema y, dentro, por resumen igual (sin mayúsculas ni acentos): cuántos usuarios piden lo mismo."""
    from utils.auditoria_chats_transcripcion import anonimizar

    sistemas = {}
    for f in filas:
        resumen = (f.get("resumen") or "").strip()
        clave_resumen = nps_comentarios.normalizar_texto(resumen) or f"sin-resumen-{f.get('respuesta_id')}"
        grupos = sistemas.setdefault(f["sistema"], {})
        grupo = grupos.setdefault(clave_resumen, {"resumen": resumen, "citas": []})
        comentario = f.get("comentario") or ""
        grupo["citas"].append({
            "comentario": anonimizar(comentario) if destino == "gerencia" else comentario,
            "telefono": (f.get("telefono") or "") if destino == "dev" else "",  # Gerencia no ve teléfonos
            "puntaje": None if f.get("puntaje") is None else int(float(f["puntaje"])),
            "respondido": _fecha_iso_local(f.get("respondido_en")) if f.get("respondido_en") else "",
            "nota": f.get("nota") or "",
            "revisado_por": f.get("revisado_por") or "",
            "escalado": _fecha_iso_local(f.get("escalado_en")),
            "tambien": [n for c, n in nps_sugerencias.DESTINOS.items() if c != destino and f.get(f"escalar_{c}")],
        })
    salida = []
    for clave, _ in multiadmin_nps.SISTEMAS:
        if clave not in sistemas:
            continue
        grupos = sorted(sistemas[clave].values(), key=lambda g: len(g["citas"]), reverse=True)
        salida.append({"clave": clave, "nombre": multiadmin_nps.NOMBRES[clave], "grupos": grupos,
                       "total": sum(len(g["citas"]) for g in grupos)})
    return salida


@nps_sistemas_bp.route("/nps-sistemas/sugerencias/escaladas", methods=["GET"])
def sugerencias_escaladas():
    from tools.auditoria_chats import _logo_informe

    destino, periodo, filas, error = _escaladas(request.args)
    params = dict(nps_periodo.params(periodo), **({"prueba": "1"} if periodo["prueba"] else {}))
    return render_template(
        "nps_sugerencias_escaladas.html",
        destino=destino,
        destinos=nps_sugerencias.DESTINOS,
        periodo=periodo,
        sistemas_agrupados=_agrupar_escaladas(filas, destino),
        total=len(filas),
        error=error,
        params=params,
        etiqueta_periodo=nps_periodo.etiqueta(periodo["desde"], periodo["hasta"]),
        etiqueta_sistemas=nps_periodo.etiqueta_sistemas(periodo),
        hoy_iso=nps_calculo.hoy().isoformat(),
        generado=datetime.now(nps_calculo.ZONA).strftime("%d/%m/%Y %H:%M"),
        logo=_logo_informe(),
    )


@nps_sistemas_bp.route("/nps-sistemas/sugerencias/escaladas.csv", methods=["GET"])
def sugerencias_escaladas_csv():
    destino, _, filas, _ = _escaladas(request.args)
    salida = io.StringIO()
    escritor = csv.writer(salida)
    encabezado = ["Sistema", "Resumen", "Puntaje", "Comentario"]
    if destino == "dev":
        encabezado.append("Teléfono")
    encabezado += ["Fecha de respuesta", "Nota", "Revisado por", "Escalado el", "Escalado a"]
    escritor.writerow(encabezado)
    for s in _agrupar_escaladas(filas, destino):
        for g in s["grupos"]:
            for c in g["citas"]:
                fila = [s["nombre"], g["resumen"], "" if c["puntaje"] is None else c["puntaje"], c["comentario"]]
                if destino == "dev":
                    fila.append(c["telefono"])
                fila += [c["respondido"], c["nota"], c["revisado_por"], c["escalado"],
                         ", ".join([nps_sugerencias.DESTINOS[destino]] + c["tambien"])]
                escritor.writerow(fila)
    nombre = f"sugerencias-nps-{destino}-{nps_calculo.hoy().isoformat()}.csv"
    return Response("\ufeff" + salida.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"'})
