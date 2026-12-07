"""Muestra aleatoria de llamadas analizadas por la IA de Multiadmin para auditarlas a mano.

Solo lee Multiadmin. Los textos pasan por `normalizar_resumen` y `cambios_detalle`, que ya quitan
datos personales; nunca se incluye el teléfono del cliente, la transcripción ni el audio.
"""

import csv
import io
import logging
import os
import random
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from utils import multiadmin_llamadas
from utils.auditoria_llamadas import cambios_detalle, normalizar_resumen
from utils.multiadmin_llamadas import MultiadminLlamadasError

logger = logging.getLogger(__name__)

CANTIDAD_MAX = 100
CANTIDAD_DEFAULT = 50
DIAS_MAX = 31
HILOS = 8
DIA_MS = 86400 * 1000

# Una fila por ticket: lo que dijo la IA y, a la derecha, lo que completa el revisor.
ENCABEZADOS = [
    "Ticket",
    "Agente",
    "Fecha",
    "Duración (s)",
    "Tipo",
    "Motivo",
    "Nota IA %",
    "Valoración IA",
    "Valoración revisor",
    "¿La IA auditó bien?",
    "Comentario",
    "Revisor",
]
ENCABEZADOS_DETALLE = ["Ticket", "Agente", "Criterio", "Peso %", "Nota IA %", "Justificación IA"]
ENCABEZADOS_COACHING = ["Ticket", "Agente", "Aciertos IA", "Mejoras IA", "Próximas acciones IA"]
# Rangos por defecto de la Nota IA %: Bien desde 85, Neutral desde 75, Mal por debajo.
# En cada Google Sheet se pueden cambiar en la pestaña «Resumen».
BIEN_DESDE = 85
NEUTRAL_DESDE = 75
# Grupos de «Turnos de trabajo» que pueden revisar; las cuentas con «Compinche» o «Admin» en el nombre
# son cuentas del sistema o administrativas, no revisores.
GRUPOS_REVISORES = ("Shift Leaders", "Admin")
NO_REVISORES = {"compinche", "admin"}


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


def valoracion_ia(puntaje):
    """Bien / Neutral / Mal según la Nota IA % y los rangos por defecto."""
    if puntaje is None or puntaje == "":
        return ""
    if puntaje >= BIEN_DESDE:
        return "Bien"
    return "Neutral" if puntaje >= NEUTRAL_DESDE else "Mal"


def filas_tickets(llamadas, revisor, tz_name):
    """Una fila por llamada con la nota de la IA y columnas vacías para el revisor."""
    return [
        [
            _vacio(llamada.get("ticket_id")),
            llamada.get("agent_number") or "",
            _fecha_local(llamada.get("fecha"), tz_name),
            _vacio(llamada.get("duracion_seg")),
            llamada.get("tipo") or "",
            llamada.get("motivo") or "",
            _vacio(llamada.get("puntaje")),
            valoracion_ia(llamada.get("puntaje")),
            "",
            "",
            "",
            revisor or "",
        ]
        for llamada in llamadas
    ]


def filas_detalle(llamadas):
    """Una fila por criterio de la rúbrica de cada llamada (desglose de la IA, solo consulta)."""
    filas = []
    for llamada in llamadas:
        for criterio in llamada.get("rubrica") or []:
            filas.append(
                [
                    _vacio(llamada.get("ticket_id")),
                    llamada.get("agent_number") or "",
                    criterio.get("nombre") or "",
                    _vacio(criterio.get("peso")),
                    _vacio(criterio.get("pct")),
                    criterio.get("justificacion") or "",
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


def revisores_disponibles(turnos):
    """Shift leaders y managers (grupos de Turnos de trabajo), sin repetidos y en orden alfabético."""
    nombres = set()
    for grupo in GRUPOS_REVISORES:
        for nombre in (turnos or {}).get(grupo) or []:
            nombre = str(nombre or "").strip()
            if nombre and not NO_REVISORES & set(nombre.lower().split()):
                nombres.add(nombre)
    return sorted(nombres, key=str.lower)


def nombre_hoja(desde, hasta, revisor):
    inicio, fin = date.fromisoformat(desde), date.fromisoformat(hasta)
    nombre = f"Auditoría IA llamadas {inicio:%d/%m}–{fin:%d/%m}"
    revisor = str(revisor or "").strip()
    return f"{nombre} · {revisor}" if revisor else nombre


def _webhook_url():
    return (os.getenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_URL") or "").strip()


def webhook_configurado():
    return bool(_webhook_url())


def enviar_a_sheets(nombre, filas, filas_detalle, filas_coach, revisores, post=requests.post):
    """Crea el Google Sheet con el Apps Script propio y devuelve su URL."""
    url = _webhook_url()
    token = (os.getenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN") or "").strip()
    if not url:
        raise RuntimeError("No está configurada la variable AUDITORIA_IA_LLAMADAS_WEBHOOK_URL.")
    if not token:
        raise RuntimeError("No está configurada la variable AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN.")

    payload = {
        "webhook_token": token,
        "sheet_name": nombre,
        "headers": ENCABEZADOS,
        "rows": filas,
        "detail_headers": ENCABEZADOS_DETALLE,
        "detail_rows": filas_detalle,
        "coaching_headers": ENCABEZADOS_COACHING,
        "coaching_rows": filas_coach,
        "reviewer_options": revisores,
        "thresholds": {"bien_desde": BIEN_DESDE, "neutral_desde": NEUTRAL_DESDE},
    }
    try:
        respuesta = post(url, json=payload, timeout=(20, 40))
    except requests.exceptions.ReadTimeout:
        raise RuntimeError(
            "La creación de la hoja tardó demasiado en responder. Es posible que el Google Sheet sí se "
            "haya creado: revisa Drive antes de volver a intentarlo."
        ) from None
    except requests.exceptions.RequestException as exc:
        # No se registra str(exc): incluye la URL del webhook.
        logger.warning("Fallo de conexión con Apps Script (%s)", type(exc).__name__)
        raise RuntimeError(
            "No se pudo conectar con Apps Script. Verifica la configuración del webhook e inténtalo de nuevo."
        ) from None

    if respuesta.status_code != 200:
        logger.warning("Apps Script respondió con estado %s", respuesta.status_code)
        if respuesta.status_code in (401, 403):
            raise RuntimeError(
                f"Apps Script rechazó el acceso ({respuesta.status_code}). Revisa que la implementación "
                "de la app web tenga «Quién tiene acceso: Cualquier usuario» y que "
                "AUDITORIA_IA_LLAMADAS_WEBHOOK_URL sea la URL vigente terminada en /exec."
            )
        if respuesta.status_code == 404:
            raise RuntimeError(
                "Apps Script no encontró el webhook (404). Revisa que AUDITORIA_IA_LLAMADAS_WEBHOOK_URL "
                "apunte a una implementación activa terminada en /exec."
            )
        raise RuntimeError(f"Apps Script respondió con estado {respuesta.status_code}. Inténtalo de nuevo en unos minutos.")

    try:
        data = respuesta.json()
    except ValueError:
        raise RuntimeError(
            "Apps Script respondió algo que no es JSON (probablemente una página de inicio de sesión de "
            "Google). Revisa que la implementación tenga acceso para «Cualquier usuario»."
        ) from None
    if not data.get("ok"):
        raise RuntimeError(data.get("error") or "No se pudo crear el Google Sheet.")
    return data.get("spreadsheet_url", "")


def csv_bytes(filas):
    """CSV (UTF-8 con BOM, para que Excel muestre bien los acentos) con una fila por ticket."""
    salida = io.StringIO()
    escritor = csv.writer(salida, lineterminator="\n")
    escritor.writerow(ENCABEZADOS)
    escritor.writerows(filas)
    return ("﻿" + salida.getvalue()).encode("utf-8")
