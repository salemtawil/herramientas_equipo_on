"""Panel de auditorías: resumen de las auditorías y gestión del criterio que usa la IA.

El Manual de procedimientos se sube en PDF, TXT o Markdown, queda como borrador y se activa a mano. La versión activa la usan
los lotes nuevos de la Auditoría de chats y la Auditoría CSAT.
"""

import logging
import re
from datetime import datetime, timedelta, timezone

from flask import Blueprint, flash, redirect, render_template, request, url_for

from utils import auditoria_criterios_equipo as equipo
from utils import auditoria_incidencias as incidencias_sistema
from utils.auditoria_chats_manual import FORMATOS_MANUAL, codigos_faltantes, secciones_desde_archivo, version_manual
from utils.auditoria_chats_store import AuditoriaChatsConfigError, AuditoriaChatsError, obtener_store
from utils.auditoria_csat_store import obtener_store_csat
from utils.chatwoot_reportes import _timezone
from utils.panel_auditorias_graficos import construir_dashboard
from utils import auditoria_pauta as pautas
from utils.errores import mensaje_error_publico

logger = logging.getLogger(__name__)

panel_auditorias_bp = Blueprint("panel_auditorias", __name__)

# Vercel corta los cuerpos de más de ~4,5 MB; más grande se carga con scripts/cargar_manual_auditoria.py.
MAX_PDF_BYTES = 4 * 1024 * 1024
RE_VERSION = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,19}$")
SEMANAS_DASHBOARD = 8

ESTADOS_LOTE = {
    "muestreando": "Eligiendo chats",
    "auditando": "Auditando",
    "limite_diario": "Límite diario de la IA",
    "completado": "Completado",
    "con_errores": "Completado con errores",
}


def _store_o_error():
    try:
        return obtener_store(), ""
    except AuditoriaChatsConfigError as exc:
        return None, str(exc)


def _versiones_en_uso(store):
    """Versión del manual → lotes en curso o con errores por reintentar que la usan."""
    en_uso = {}
    for lote in store.lotes_en_curso():
        version = (lote.get("alcance_detalle") or {}).get("manual_version")
        if version:
            en_uso.setdefault(version, []).append(lote)
    return en_uso


def _datos_manual(store):
    versiones = store.listar_versiones_manual()
    activa = store.version_manual_activa()
    en_uso = _versiones_en_uso(store)
    referenciados = equipo.codigos_referenciados()
    for fila in versiones:
        indice = store.indice_manual(fila["version"])
        fila["indice"] = indice
        fila["rubrica"] = resumen_rubrica(pautas.rubrica_de_version(store, fila["version"])[0])
        # Un manual con rúbrica propia no depende de las secciones que usaba QA-1.1.
        fila["faltantes"] = [] if fila["rubrica"] else codigos_faltantes([s["codigo"] for s in indice], referenciados)
        fila["en_uso"] = en_uso.get(fila["version"], [])
    respaldo = None
    if not activa and store.indice_manual(version_manual()):
        respaldo = version_manual()
    return versiones, activa, respaldo


def resumen_rubrica(rubrica):
    """Lo que el panel muestra de la rúbrica de un manual (o None si no trae)."""
    if not rubrica:
        return None
    return {
        "criterios": rubrica["criterios"],
        "verificaciones": sum(len(c["verificaciones"]) for c in rubrica["criterios"]),
        "bandas": rubrica.get("bandas") or [],
        "cobertura_minima": rubrica.get("cobertura_minima"),
        "atribucion": rubrica.get("atribucion") or [],
        "etiquetas_resultados": rubrica.get("etiquetas_resultados") or {},
        "valores": rubrica.get("valores") or {},
        "secciones": rubrica.get("secciones") or {},
    }


def texto_rubrica_subida(rubrica):
    if not rubrica:
        return ""
    r = resumen_rubrica(rubrica)
    partes = [f"{len(r['criterios'])} criterios", f"{r['verificaciones']} verificaciones"]
    if r["bandas"]:
        partes.append(f"{len(r['bandas'])} bandas")
    if r["atribucion"]:
        partes.append("atribución para CSAT")
    return "Trae su propia rúbrica (" + ", ".join(partes) + "): al activarlo pasa a ser el criterio de chats y CSAT."


def _pautas_por_lote(store):
    try:
        return {lote["id"]: pautas.pauta_de_lote(lote) for lote in store.listar_lotes(limite=200)}
    except AuditoriaChatsError as exc:
        logger.warning("Panel de auditorías sin pautas de lotes: %s", exc)
        return {}


def _ultimo_lote(store):
    lotes = store.listar_lotes(limite=1)
    return lotes[0] if lotes else None


def _periodos_csat():
    try:
        return obtener_store_csat().listar_periodos(limite=SEMANAS_DASHBOARD, solo_oficiales=True), ""
    except Exception as exc:
        logger.warning("Panel de auditorías sin datos de CSAT: %s", exc)
        return [], mensaje_error_publico(exc, "No se pudo leer la Auditoría CSAT")


def _chats_recientes(store):
    desde = (datetime.now(timezone.utc) - timedelta(weeks=SEMANAS_DASHBOARD)).isoformat()
    return store.chats_para_historial(desde)


@panel_auditorias_bp.route("/auditorias/", methods=["GET"])
def index():
    store, error_store = _store_o_error()
    avisos = []
    versiones, activa, respaldo, lote, chats, pautas_lotes = [], None, None, None, [], {}
    incidencias = []
    if store:
        try:
            versiones, activa, respaldo = _datos_manual(store)
        except AuditoriaChatsError as exc:
            avisos.append(
                mensaje_error_publico(exc, "No se pudieron leer las versiones del manual")
                + " Ejecuta la última parte de supabase_chat_audits.sql en Supabase."
            )
        try:
            lote = _ultimo_lote(store)
        except AuditoriaChatsError as exc:
            avisos.append(mensaje_error_publico(exc, "No se pudo leer la Auditoría de chats"))
        try:
            chats = _chats_recientes(store)
        except AuditoriaChatsError as exc:
            avisos.append(mensaje_error_publico(exc, "No se pudieron leer los chats auditados"))
        pautas_lotes = _pautas_por_lote(store)
        try:
            incidencias = store.listar_incidencias(
                (datetime.now(timezone.utc).date() - timedelta(days=incidencias_sistema.DIAS_LISTA)).isoformat()
            )
        except AuditoriaChatsError as exc:
            avisos.append(
                mensaje_error_publico(exc, "No se pudieron leer las incidencias del sistema")
                + " Ejecuta supabase_audit_incidents.sql en Supabase."
            )
    periodos, error_csat = _periodos_csat()
    if error_csat:
        avisos.append(error_csat)
    version_en_vigor = activa or respaldo
    rubrica_activa = next((v["rubrica"] for v in versiones if v["version"] == version_en_vigor), None)
    pauta_activa = pautas.PAUTA_QA
    if rubrica_activa and store:
        pauta_activa = pautas.pauta_desde_rubrica(pautas.rubrica_de_version(store, version_en_vigor)[0])
    dashboard = construir_dashboard(chats, periodos, _timezone(), pautas_lotes, pauta_activa,
                                    request.args.get("criterio"))

    return render_template(
        "panel_auditorias.html",
        error_store=error_store,
        avisos=avisos,
        versiones=versiones,
        activa=activa,
        respaldo=respaldo,
        lote=lote,
        estados_lote=ESTADOS_LOTE,
        dashboard=dashboard,
        semanas_dashboard=SEMANAS_DASHBOARD,
        version_en_vigor=version_en_vigor,
        rubrica_activa=rubrica_activa,
        tiempos=equipo.TIEMPOS,
        reglas=equipo.REGLAS,
        referenciados=equipo.codigos_referenciados(),
        max_mb=MAX_PDF_BYTES // (1024 * 1024),
        incidencias=incidencias,
        etiqueta_incidencia=incidencias_sistema.etiqueta,
        dias_incidencias=incidencias_sistema.DIAS_LISTA,
        max_sistema=incidencias_sistema.MAX_SISTEMA,
        max_descripcion=incidencias_sistema.MAX_DESCRIPCION,
    )


def _volver(mensaje, categoria="warning"):
    flash(mensaje, categoria)
    return redirect(url_for("panel_auditorias.index"))


@panel_auditorias_bp.route("/auditorias/manual", methods=["POST"])
def subir_manual():
    store, error_store = _store_o_error()
    if not store:
        return _volver(error_store)
    version = (request.form.get("version") or "").strip()
    archivo = request.files.get("manual")
    if not RE_VERSION.match(version):
        return _volver("Escribe una versión válida (por ejemplo 3.1): letras, números, punto o guion.")
    if not archivo or not archivo.filename:
        return _volver("Elige el archivo del manual.")
    nombre = archivo.filename.lower()
    if not nombre.endswith(FORMATOS_MANUAL):
        return _volver("El manual tiene que ser PDF, TXT o Markdown (.md).")
    contenido = archivo.read(MAX_PDF_BYTES + 1)
    if len(contenido) > MAX_PDF_BYTES:
        return _volver(
            f"El archivo pesa más de {MAX_PDF_BYTES // (1024 * 1024)} MB. Cárgalo con scripts/cargar_manual_auditoria.py."
        )

    try:
        if any(v["version"] == version for v in store.listar_versiones_manual()) or store.indice_manual(version):
            return _volver(f"La versión {version} ya existe. Bórrala primero o usa otro número.")
        secciones = secciones_desde_archivo(nombre, contenido)
    except AuditoriaChatsError as exc:
        return _volver(mensaje_error_publico(exc, "No se pudo leer el manual guardado"))
    except Exception as exc:
        logger.warning("No se pudo procesar el archivo del manual: %s", exc)
        if nombre.endswith(".pdf"):
            return _volver(
                "No se pudo leer el PDF. Debe tener texto seleccionable y un ÍNDICE con los números de sección."
            )
        return _volver("No se pudo leer el archivo. Guárdalo como texto UTF-8 (.txt o .md).")
    if not secciones:
        if nombre.endswith(".pdf"):
            return _volver("No se encontraron secciones de Customer Service ni Finanzas en el PDF.")
        return _volver(
            "No se encontraron secciones. Cada sección debe empezar en su propia línea con el número y el título, "
            "por ejemplo «1.1.1 Atención por chat» o «### 1.1.1 Atención por chat»."
        )

    try:
        store.guardar_manual(version, secciones)
        store.registrar_version_manual(
            version, archivo.filename[:120], len(secciones), sum(len(s["texto"]) for s in secciones)
        )
    except AuditoriaChatsError as exc:
        return _volver(mensaje_error_publico(exc, "No se pudo guardar el manual"))

    mensaje = f"Manual {version} guardado como borrador con {len(secciones)} secciones."
    rubrica = pautas.rubrica_desde_secciones(secciones, version)
    if rubrica:
        return _volver(f"{mensaje} {texto_rubrica_subida(rubrica)} Revísalo y actívalo cuando quieras.", "success")
    faltantes = codigos_faltantes([s["codigo"] for s in secciones], equipo.codigos_referenciados())
    mensaje += " No trae rúbrica propia: se auditará con QA-1.1."
    if faltantes:
        return _volver(mensaje + f" Ojo: faltan {len(faltantes)} secciones que usan las auditorías; revísalas antes de activarlo.")
    return _volver(mensaje + " Revísalo y actívalo cuando quieras.", "success")


@panel_auditorias_bp.route("/auditorias/manual/<version>/activar", methods=["POST"])
def activar_manual(version):
    store, error_store = _store_o_error()
    if not store:
        return _volver(error_store)
    try:
        if not any(v["version"] == version for v in store.listar_versiones_manual()):
            return _volver(f"La versión {version} no existe.")
        if not store.indice_manual(version):
            return _volver(f"La versión {version} no tiene secciones cargadas.")
        store.activar_version_manual(version)
    except AuditoriaChatsError as exc:
        return _volver(mensaje_error_publico(exc, "No se pudo activar el manual"))
    return _volver(f"Manual {version} activo: lo usan los lotes nuevos de chats y la Auditoría CSAT.", "success")


@panel_auditorias_bp.route("/auditorias/manual/<version>/borrar", methods=["POST"])
def borrar_manual(version):
    store, error_store = _store_o_error()
    if not store:
        return _volver(error_store)
    try:
        if store.version_manual_activa() == version:
            return _volver("No se puede borrar el manual activo. Activa otra versión primero.")
        if version in _versiones_en_uso(store):
            return _volver(f"Hay lotes de chats en curso o con errores por reintentar que usan la versión {version}. Espera a que terminen o bórralos.")
        store.borrar_version_manual(version)
        pautas.olvidar_version(version)
    except AuditoriaChatsError as exc:
        return _volver(mensaje_error_publico(exc, "No se pudo borrar el manual"))
    return _volver(f"Manual {version} borrado.", "success")


@panel_auditorias_bp.route("/auditorias/incidencias", methods=["POST"])
def crear_incidencia():
    store, error_store = _store_o_error()
    if not store:
        return _volver(error_store)
    try:
        datos = incidencias_sistema.validar(request.form)
    except ValueError as exc:
        return _volver(str(exc))
    try:
        store.crear_incidencia(datos)
    except AuditoriaChatsError as exc:
        return _volver(mensaje_error_publico(exc, "No se pudo guardar la incidencia"))
    return _volver("Incidencia registrada. La IA la tendrá en cuenta en lo que se audite desde ahora.", "success")


@panel_auditorias_bp.route("/auditorias/incidencias/<incidencia_id>/borrar", methods=["POST"])
def borrar_incidencia(incidencia_id):
    store, error_store = _store_o_error()
    if not store:
        return _volver(error_store)
    try:
        store.borrar_incidencia(incidencia_id)
    except AuditoriaChatsError as exc:
        return _volver(mensaje_error_publico(exc, "No se pudo borrar la incidencia"))
    return _volver("Incidencia borrada.", "success")
