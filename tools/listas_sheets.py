"""Listas en Sheets: links de Google Sheets del equipo, seguidos a mano."""

import logging
import uuid

from flask import Blueprint, flash, redirect, render_template, request, url_for

from utils import listas_sheets

listas_sheets_bp = Blueprint("listas_sheets", __name__)
logger = logging.getLogger(__name__)

NO_EXISTE = "Esa lista ya no existe."
CAMPOS = ("link", "nombre", "responsable", "nota", "estado")


def _filtros(origen, prefijo=""):
    estado = origen.get(prefijo + "estado", "")
    return {
        "q": origen.get(prefijo + "q", "").strip(),
        "estado": estado if estado in listas_sheets.FILTROS_ESTADO else "activas",
    }


def _params(filtros):
    """Filtros que no son el valor por defecto, para armar las URL."""
    return {clave: valor for clave, valor in filtros.items() if valor and valor != "activas"}


def _volver(filtros):
    return redirect(url_for("listas_sheets.index", **_params(filtros)))


def _id_valido(texto):
    try:
        return str(uuid.UUID(texto))
    except ValueError:
        return ""


def _store():
    """(store, "") o (None, motivo) si no hay dónde guardar."""
    try:
        return listas_sheets.obtener_store(), ""
    except listas_sheets.ListasError as exc:
        logger.exception("Listas en Sheets sin almacenamiento")
        return None, str(exc)


def _pagina(store, filtros, error_store="", form=None, editar_id="", aviso="", codigo=200):
    filas = []
    if store is not None:
        try:
            filas = store.listar()
        except listas_sheets.ListasError as exc:
            logger.exception("No se pudieron leer las listas")
            error_store = str(exc)

    visibles = [
        dict(
            fila,
            hace=listas_sheets.hace_cuanto(fila.get("updated_at")),
            olvidada=listas_sheets.esta_olvidada(fila),
        )
        for fila in listas_sheets.filtrar(filas, filtros["estado"], filtros["q"])
    ]
    return (
        render_template(
            "listas_sheets.html",
            filas=visibles,
            total=len(filas),
            filtros=filtros,
            params=_params(filtros),
            form=form or {"estado": "pendiente"},
            editar_id=editar_id,
            aviso=aviso,
            error_store=error_store,
            estados=listas_sheets.ESTADOS,
            filtros_estado=listas_sheets.FILTROS_ESTADO,
            maximos=listas_sheets.MAXIMOS,
            dias_olvidada=listas_sheets.DIAS_OLVIDADA,
        ),
        codigo,
    )


@listas_sheets_bp.route("/listas-sheets")
def index():
    filtros = _filtros(request.args)
    store, error_store = _store()
    editar = request.args.get("editar", "")
    form, editar_id, aviso = None, "", ""
    if store is not None and editar:
        id_lista = _id_valido(editar)
        try:
            fila = store.obtener(id_lista) if id_lista else None
            if fila:
                form, editar_id = dict(fila, link=fila["url"]), id_lista
            else:
                aviso = NO_EXISTE
        except listas_sheets.ListasError as exc:
            logger.exception("No se pudo leer la lista %s", id_lista)
            aviso = str(exc)
    return _pagina(store, filtros, error_store, form, editar_id, aviso)


@listas_sheets_bp.route("/listas-sheets/guardar", methods=["POST"])
def guardar():
    filtros = _filtros(request.form, "f_")
    store, error_store = _store()
    if store is None:
        return _pagina(store, filtros, error_store)

    enviado = request.form.get("id", "")
    id_lista = _id_valido(enviado)
    if enviado and not id_lista:
        flash(NO_EXISTE, "warning")
        return _volver(filtros)

    form = {campo: request.form.get(campo, "") for campo in CAMPOS}
    try:
        datos = listas_sheets.validar_lista(form)
    except ValueError as exc:
        return _pagina(store, filtros, form=form, editar_id=id_lista, aviso=str(exc), codigo=400)

    try:
        fila = store.actualizar(id_lista, datos) if id_lista else store.crear(datos)
    except listas_sheets.ListaDuplicada:
        return _pagina(store, filtros, form=form, editar_id=id_lista,
                       aviso=_aviso_duplicado(store, datos["sheet_id"]), codigo=400)
    except listas_sheets.ListasError as exc:
        logger.exception("No se pudo guardar la lista")
        return _pagina(store, filtros, form=form, editar_id=id_lista, aviso=str(exc))

    if id_lista and not fila:
        flash(NO_EXISTE, "warning")
    else:
        flash(f"Lista «{datos['nombre']}» guardada.", "success")
    return _volver(filtros)


def _aviso_duplicado(store, sheet_id):
    try:
        fila = store.por_sheet(sheet_id)
    except listas_sheets.ListasError:
        logger.exception("No se pudo buscar la lista duplicada")
        fila = None
    if not fila:
        return "Ese Sheet ya está guardado."
    estado = listas_sheets.ESTADOS.get(fila.get("estado"), fila.get("estado"))
    return f"Ese Sheet ya está guardado como «{fila.get('nombre')}» ({estado})."


@listas_sheets_bp.route("/listas-sheets/estado", methods=["POST"])
def cambiar_estado():
    filtros = _filtros(request.form, "f_")
    store, error_store = _store()
    if store is None:
        return _pagina(store, filtros, error_store)

    id_lista = _id_valido(request.form.get("id", ""))
    estado = request.form.get("estado", "")
    if estado not in listas_sheets.ESTADOS:
        flash("Elige un estado válido.", "warning")
        return _volver(filtros)
    try:
        fila = store.actualizar(id_lista, {"estado": estado}) if id_lista else None
    except listas_sheets.ListasError as exc:
        logger.exception("No se pudo cambiar el estado de la lista %s", id_lista)
        flash(str(exc), "warning")
        return _volver(filtros)

    if fila:
        flash(f"«{fila['nombre']}» quedó como {listas_sheets.ESTADOS[estado]}.", "success")
    else:
        flash(NO_EXISTE, "warning")
    return _volver(filtros)
