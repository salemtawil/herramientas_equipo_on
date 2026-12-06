"""Incidencias del sistema registradas por el equipo (por ejemplo, «03/12: se cayó el He llegado").

La IA de chats y la de CSAT reciben las incidencias del día de cada conversación para no cargarle al agente un
problema del cliente causado por la falla. La incidencia no autoriza al agente a confirmar la falla al cliente.
"""

import logging
from datetime import date, datetime, timedelta

logger = logging.getLogger(__name__)

MAX_SISTEMA = 80
MAX_DESCRIPCION = 500
DIAS_LISTA = 60
CAMPOS = ("id", "sistema", "descripcion", "fecha_inicio", "fecha_fin", "hora_inicio", "hora_fin")


def _fecha(valor, nombre, obligatoria=True):
    texto = str(valor or "").strip()
    if not texto:
        if obligatoria:
            raise ValueError(f"Indica la {nombre}.")
        return None
    try:
        return date.fromisoformat(texto)
    except ValueError as exc:
        raise ValueError(f"La {nombre} no es válida.") from exc


def _hora(valor):
    texto = str(valor or "").strip()
    if not texto:
        return None
    try:
        return datetime.strptime(texto[:5], "%H:%M").strftime("%H:%M")
    except ValueError as exc:
        raise ValueError("La hora no es válida (usa HH:MM).") from exc


def validar(form):
    """Datos del formulario del Panel → fila para el store. Lanza ValueError con un mensaje para el usuario."""
    inicio = _fecha(form.get("fecha_inicio"), "fecha de inicio")
    fin = _fecha(form.get("fecha_fin"), "fecha de fin", obligatoria=False) or inicio
    if fin < inicio:
        raise ValueError("La fecha de fin no puede ser anterior al inicio.")
    sistema = str(form.get("sistema") or "").strip()
    descripcion = str(form.get("descripcion") or "").strip()
    if not sistema:
        raise ValueError("Indica el sistema afectado.")
    if not descripcion:
        raise ValueError("Describe la incidencia.")
    if len(sistema) > MAX_SISTEMA:
        raise ValueError(f"El sistema admite hasta {MAX_SISTEMA} caracteres.")
    if len(descripcion) > MAX_DESCRIPCION:
        raise ValueError(f"La descripción admite hasta {MAX_DESCRIPCION} caracteres.")
    return {
        "fecha_inicio": inicio.isoformat(),
        "fecha_fin": fin.isoformat(),
        "hora_inicio": _hora(form.get("hora_inicio")),
        "hora_fin": _hora(form.get("hora_fin")),
        "sistema": sistema,
        "descripcion": descripcion,
    }


def dia_local(valor_iso, tz):
    """Día de una fecha ISO en la zona del equipo. Una fecha sin zona horaria se toma tal cual."""
    if not valor_iso:
        return None
    try:
        momento = datetime.fromisoformat(str(valor_iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (momento.astimezone(tz) if momento.tzinfo else momento).date()


def _hhmm(valor):
    return str(valor)[:5] if valor else None


def para_fecha(incidencias, dia):
    """Incidencias cuyo rango de días incluye `dia`, con los campos que necesita la IA."""
    if dia is None:
        return []
    clave = dia.isoformat()
    return [
        {c: (_hhmm(i.get(c)) if c.startswith("hora") else i.get(c)) for c in CAMPOS}
        for i in incidencias
        if str(i.get("fecha_inicio")) <= clave <= str(i.get("fecha_fin") or i.get("fecha_inicio"))
    ]


def leer(store, dias=DIAS_LISTA):
    """Incidencias que terminan en los últimos `dias` días. Si no se pueden leer, lista vacía (no bloquea)."""
    if store is None:
        return []
    try:
        return store.listar_incidencias((date.today() - timedelta(days=dias)).isoformat())
    except Exception as exc:  # la auditoría sigue sin incidencias
        logger.warning("No se pudieron leer las incidencias del sistema: %s", exc)
        return []


def _corta(valor):
    return date.fromisoformat(str(valor)[:10]).strftime("%d/%m")


def etiqueta(incidencia):
    """«He llegado (03/12, 10:00–14:00)», «Pagos (02/12 – 03/12)»."""
    inicio, fin = _corta(incidencia["fecha_inicio"]), _corta(incidencia.get("fecha_fin") or incidencia["fecha_inicio"])
    desde, hasta = _hhmm(incidencia.get("hora_inicio")), _hhmm(incidencia.get("hora_fin"))
    if inicio != fin:
        cuando = f"{inicio}{' ' + desde if desde else ''} – {fin}{' ' + hasta if hasta else ''}"
    elif desde and hasta:
        cuando = f"{inicio}, {desde}–{hasta}"
    elif desde:
        cuando = f"{inicio}, desde {desde}"
    elif hasta:
        cuando = f"{inicio}, hasta {hasta}"
    else:
        cuando = inicio
    return f"{incidencia['sistema']} ({cuando})"
