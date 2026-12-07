"""Muestra aleatoria de llamadas analizadas por la IA de Multiadmin para auditarlas a mano.

Solo lee Multiadmin. Los textos pasan por `normalizar_resumen` y `cambios_detalle`, que ya quitan
datos personales; nunca se incluye el teléfono del cliente, la transcripción ni el audio.
"""

import random
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from utils import multiadmin_llamadas
from utils.auditoria_llamadas import cambios_detalle, normalizar_resumen
from utils.multiadmin_llamadas import MultiadminLlamadasError

CANTIDAD_MAX = 100
CANTIDAD_DEFAULT = 50
DIAS_MAX = 31
HILOS = 8
DIA_MS = 86400 * 1000

ENCABEZADOS = [
    "Ticket",
    "Agente",
    "Fecha",
    "Duración (s)",
    "Tipo",
    "Motivo",
    "Puntaje IA general",
    "Criterio",
    "Peso %",
    "Nota IA %",
    "Justificación IA",
    "Nota humana %",
    "¿De acuerdo con la IA?",
    "Comentario",
    "Revisor",
]
ENCABEZADOS_COACHING = ["Ticket", "Agente", "Aciertos IA", "Mejoras IA", "Próximas acciones IA"]


class FormularioInvalido(ValueError):
    pass


def _fecha(texto, etiqueta):
    try:
        return date.fromisoformat(str(texto or "").strip())
    except ValueError:
        raise FormularioInvalido(f"Indica una fecha «{etiqueta}» válida.") from None


def validar_formulario(desde, hasta, cantidad, tz_name):
    """(desde_ms, hasta_ms, cantidad); `hasta` incluye el día completo."""
    inicio, fin = _fecha(desde, "desde"), _fecha(hasta, "hasta")
    if fin < inicio:
        raise FormularioInvalido("La fecha «hasta» no puede ser anterior a «desde».")
    if (fin - inicio).days + 1 > DIAS_MAX:
        raise FormularioInvalido(f"El rango puede tener como máximo {DIAS_MAX} días.")
    try:
        cantidad = int(str(cantidad).strip())
    except ValueError:
        raise FormularioInvalido("La cantidad de llamadas debe ser un número.") from None
    if not 1 <= cantidad <= CANTIDAD_MAX:
        raise FormularioInvalido(f"La cantidad de llamadas debe estar entre 1 y {CANTIDAD_MAX}.")
    tz = ZoneInfo(tz_name)
    desde_ms = int(datetime.combine(inicio, datetime.min.time(), tz).timestamp() * 1000)
    hasta_ms = int(datetime.combine(fin + timedelta(days=1), datetime.min.time(), tz).timestamp() * 1000) - 1
    return desde_ms, hasta_ms, cantidad


def _listar_rango(desde_ms, hasta_ms, multiadmin):
    ventanas = [(d, min(d + DIA_MS - 1, hasta_ms)) for d in range(desde_ms, hasta_ms + 1, DIA_MS)]
    with ThreadPoolExecutor(max_workers=HILOS) as pool:
        # Un día que falla corta todo: sin la lista completa el sorteo no sería aleatorio.
        dias = list(pool.map(lambda v: multiadmin.listar_llamadas(v[0], v[1]), ventanas))
    return [item for dia in dias for item in dia]


def _con_detalle(llamada, multiadmin):
    try:
        extra = cambios_detalle(multiadmin.detalle_llamada(llamada["linea"], llamada["record_key"]))
    except MultiadminLlamadasError:
        return None
    if not extra["rubrica"]:
        return None
    return {**llamada, **extra}


def generar_muestra(desde_ms, hasta_ms, cantidad, multiadmin=multiadmin_llamadas, rng=random):
    """{llamadas, total_rango, elegibles, fallidas}: sorteo simple entre las llamadas con conversación."""
    items = _listar_rango(desde_ms, hasta_ms, multiadmin)
    elegibles = [
        llamada
        for llamada in (normalizar_resumen(i) for i in items)
        if not llamada["sin_conversacion"] and llamada["record_key"] and llamada["linea"]
    ]
    elegidas = rng.sample(elegibles, min(cantidad, len(elegibles)))
    with ThreadPoolExecutor(max_workers=HILOS) as pool:
        completas = list(pool.map(lambda l: _con_detalle(l, multiadmin), elegidas))
    llamadas = sorted((l for l in completas if l), key=lambda l: l["fecha"] or "")
    return {
        "llamadas": llamadas,
        "total_rango": len(items),
        "elegibles": len(elegibles),
        "fallidas": len(elegidas) - len(llamadas),
    }


def _fecha_local(iso, tz_name):
    if not iso:
        return ""
    return datetime.fromisoformat(iso).astimezone(ZoneInfo(tz_name)).strftime("%d/%m/%Y %H:%M")


def _vacio(valor):
    return "" if valor is None else valor


def filas_criterios(llamadas, revisor, tz_name):
    """Una fila por criterio de la rúbrica de cada llamada, con columnas vacías para el revisor."""
    filas = []
    for llamada in llamadas:
        base = [
            _vacio(llamada.get("ticket_id")),
            llamada.get("agent_number") or "",
            _fecha_local(llamada.get("fecha"), tz_name),
            _vacio(llamada.get("duracion_seg")),
            llamada.get("tipo") or "",
            llamada.get("motivo") or "",
            _vacio(llamada.get("puntaje")),
        ]
        for criterio in llamada.get("rubrica") or []:
            filas.append(
                base
                + [
                    criterio.get("nombre") or "",
                    _vacio(criterio.get("peso")),
                    _vacio(criterio.get("pct")),
                    criterio.get("justificacion") or "",
                    "",
                    "",
                    "",
                    revisor or "",
                ]
            )
    return filas


def filas_coaching(llamadas):
    """Una fila por llamada con el coaching que dio la IA."""
    filas = []
    for llamada in llamadas:
        coaching = llamada.get("coaching") or {}
        filas.append(
            [
                _vacio(llamada.get("ticket_id")),
                llamada.get("agent_number") or "",
                "\n".join(coaching.get("aciertos") or []),
                "\n".join(coaching.get("mejoras") or []),
                "\n".join(coaching.get("proximas_acciones") or []),
            ]
        )
    return filas


def nombre_hoja(desde, hasta, revisor):
    inicio, fin = date.fromisoformat(desde), date.fromisoformat(hasta)
    nombre = f"Auditoría IA llamadas {inicio:%d/%m}–{fin:%d/%m}"
    revisor = str(revisor or "").strip()
    return f"{nombre} · {revisor}" if revisor else nombre
