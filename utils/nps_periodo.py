"""Periodo (desde/hasta) y sistemas elegidos en las pantallas de NPS, leídos de un formulario GET/POST."""

import calendar
from datetime import date, datetime, timedelta

from utils import multiadmin_nps, nps_calculo

MAX_DIAS = 180
SEMANAS_DEFECTO = 8
ATAJOS = {
    "4s": "Últimas 4 semanas",
    "8s": "Últimas 8 semanas",
    "12s": "Últimas 12 semanas",
    "mes": "Este mes",
    "mes_anterior": "Mes anterior",
}
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _lunes(dia):
    return dia - timedelta(days=dia.weekday())


def rango_atajo(atajo, hoy):
    """(desde, hasta) de un atajo, o None si no existe."""
    if atajo in ("4s", "8s", "12s"):
        semanas = int(atajo[:-1])
        return _lunes(hoy) - timedelta(weeks=semanas - 1), hoy
    if atajo == "mes":
        return date(hoy.year, hoy.month, 1), hoy
    if atajo == "mes_anterior":
        primero = date(hoy.year, hoy.month, 1)
        fin = primero - timedelta(days=1)
        return date(fin.year, fin.month, 1), fin
    return None


def _valores(fuente, nombre):
    if hasattr(fuente, "getlist"):
        return [v for v in fuente.getlist(nombre) if v]
    valor = fuente.get(nombre)
    if isinstance(valor, (list, tuple)):
        return [v for v in valor if v]
    return [valor] if valor else []


def _fecha(valor):
    try:
        return date.fromisoformat(str(valor or "").strip())
    except ValueError:
        return None


def leer(fuente, prefijo="", hoy=None):
    """Lee desde/hasta/sistemas (o un atajo) y los deja válidos.

    Devuelve {desde, hasta, sistemas, todos, atajo, aviso}. `sistemas` es la lista de claves elegidas en el
    orden del multiadmin; `todos` indica que no se filtró por sistema.
    """
    hoy = hoy or nps_calculo.hoy()
    aviso = ""
    atajo = (fuente.get(f"{prefijo}atajo") or "").strip()
    semanas_viejo = (fuente.get(f"{prefijo}semanas") or "").strip()  # enlaces de antes del selector
    if not atajo and semanas_viejo in ("4", "8", "12"):
        atajo = f"{semanas_viejo}s"

    desde, hasta = _fecha(fuente.get(f"{prefijo}desde")), _fecha(fuente.get(f"{prefijo}hasta"))
    if atajo in ATAJOS:  # un botón de atajo manda también las fechas del formulario: gana el atajo
        desde, hasta = rango_atajo(atajo, hoy)
    else:
        atajo = ""
        if desde is None and hasta is None:
            desde, hasta = rango_atajo(f"{SEMANAS_DEFECTO}s", hoy)
            atajo = f"{SEMANAS_DEFECTO}s"
        hasta = min(hasta or hoy, hoy)
        desde = desde or hasta - timedelta(weeks=SEMANAS_DEFECTO) + timedelta(days=1)
        if desde > hasta:
            desde, hasta = hasta, desde
    if (hasta - desde).days + 1 > MAX_DIAS:
        desde = hasta - timedelta(days=MAX_DIAS - 1)
        aviso = f"El periodo máximo es de {MAX_DIAS} días; se muestra desde el {desde.strftime('%d/%m/%Y')}."
        atajo = ""

    pedidos = set(_valores(fuente, f"{prefijo}sistemas")) | set(_valores(fuente, f"{prefijo}sistema"))
    sistemas = [c for c, _ in multiadmin_nps.SISTEMAS if c in pedidos]
    todos = not sistemas or len(sistemas) == len(multiadmin_nps.SISTEMAS)
    if todos:
        sistemas = [c for c, _ in multiadmin_nps.SISTEMAS]
    return {"desde": desde, "hasta": hasta, "sistemas": sistemas, "todos": todos, "atajo": atajo, "aviso": aviso}


def params(periodo, prefijo=""):
    """Parámetros de URL que reproducen el periodo y los sistemas."""
    salida = {f"{prefijo}desde": periodo["desde"].isoformat(), f"{prefijo}hasta": periodo["hasta"].isoformat()}
    if not periodo["todos"]:
        salida[f"{prefijo}sistemas"] = list(periodo["sistemas"])
    return salida


def lunes_del_rango(desde, hasta):
    """Lunes de cada semana que toca el rango, del más antiguo al más reciente."""
    lunes, fin = _lunes(desde), _lunes(hasta)
    semanas = []
    while lunes <= fin:
        semanas.append(lunes)
        lunes += timedelta(weeks=1)
    return semanas


def es_semana_parcial(lunes, desde, hasta, hoy=None):
    """La semana no cae entera dentro del rango, o todavía no termina."""
    hoy = hoy or nps_calculo.hoy()
    domingo = lunes + timedelta(days=6)
    return lunes < desde or domingo > hasta or domingo >= hoy


def periodo_anterior(desde, hasta):
    """Rango de la misma duración que termina el día antes de `desde` (para comparar el NPS)."""
    hasta_anterior = desde - timedelta(days=1)
    return hasta_anterior - (hasta - desde), hasta_anterior


def rango_ms(desde, hasta):
    inicio = datetime.combine(desde, datetime.min.time(), nps_calculo.ZONA)
    fin = datetime.combine(hasta + timedelta(days=1), datetime.min.time(), nps_calculo.ZONA)
    return int(inicio.timestamp() * 1000), int(fin.timestamp() * 1000) - 1


def etiqueta(desde, hasta):
    if desde == hasta:
        return f"{desde.day} {MESES[desde.month - 1]} {desde.year}"
    if desde.year == hasta.year:
        return f"{desde.day} {MESES[desde.month - 1]} – {hasta.day} {MESES[hasta.month - 1]} {hasta.year}"
    return f"{desde.day} {MESES[desde.month - 1]} {desde.year} – {hasta.day} {MESES[hasta.month - 1]} {hasta.year}"


def etiqueta_sistemas(periodo):
    if periodo["todos"]:
        return "Los 8 sistemas"
    return ", ".join(multiadmin_nps.NOMBRES[c] for c in periodo["sistemas"])


def ultimo_dia_del_mes(dia):
    return date(dia.year, dia.month, calendar.monthrange(dia.year, dia.month)[1])
