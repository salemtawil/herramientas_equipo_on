"""Cálculo de NPS por semana con las mismas escalas que el multiadmin."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ZONA = ZoneInfo("America/New_York")
MINIMO_CONFIABLE = 5


def categoria(puntaje):
    if puntaje is None:
        return None
    if puntaje >= 9:
        return "promotor"
    if puntaje >= 7:
        return "pasivo"
    return "detractor"


def es_detractor(respuesta):
    return categoria(respuesta.get("puntaje")) == "detractor"


def resumen(respuestas):
    conteo = {"promotor": 0, "pasivo": 0, "detractor": 0}
    for r in respuestas:
        cat = categoria(r.get("puntaje"))
        if cat:
            conteo[cat] += 1
    con_puntaje = sum(conteo.values())
    exacto = (conteo["promotor"] - conteo["detractor"]) / con_puntaje * 100 if con_puntaje else None
    nps = round(exacto) if exacto is not None else None
    return {
        # Con 2 decimales, como lo muestra Mixpanel (p. ej. 71.43); `nps` queda entero para tablas y gráficos.
        "nps_decimal": round(exacto, 2) if exacto is not None else None,
        "respuestas": len(respuestas),
        "con_puntaje": con_puntaje,
        "promotores": conteo["promotor"],
        "pasivos": conteo["pasivo"],
        "detractores": conteo["detractor"],
        "nps": nps,
        "confiable": con_puntaje >= MINIMO_CONFIABLE,
    }


def lunes_de(creado_ms):
    dia = datetime.fromtimestamp(creado_ms / 1000, ZONA).date()
    return dia - timedelta(days=dia.weekday())


def semanas(n, ahora=None):
    """Los últimos n lunes, del más antiguo al más reciente (incluye la semana en curso)."""
    ahora = ahora or datetime.now(ZONA)
    actual = lunes_de(ahora.timestamp() * 1000)
    return [actual - timedelta(weeks=i) for i in range(n - 1, -1, -1)]


def rango_ms(lunes):
    """Desde el primer lunes 00:00 hasta el domingo final 23:59:59.999 (hora de Nueva York)."""
    inicio = datetime.combine(lunes[0], datetime.min.time(), ZONA)
    fin = datetime.combine(lunes[-1] + timedelta(days=7), datetime.min.time(), ZONA)
    return int(inicio.timestamp() * 1000), int(fin.timestamp() * 1000) - 1


def _por_semana(respuestas, lunes):
    grupos = {l: [] for l in lunes}
    for r in respuestas:
        if r.get("creado_ms") is None:
            continue
        clave = lunes_de(r["creado_ms"])
        if clave in grupos:
            grupos[clave].append(r)
    return grupos


def tabla(por_sistema, lunes, nombres):
    filas, todas = [], []
    for clave, datos in por_sistema.items():
        respuestas = datos.get("respuestas") or []
        grupos = _por_semana(respuestas, lunes)
        en_rango = [r for l in lunes for r in grupos[l]]
        todas.extend(en_rango)
        filas.append({
            "clave": clave,
            "nombre": nombres.get(clave, clave),
            "error": datos.get("error") or "",
            "celdas": [resumen(grupos[l]) for l in lunes],
            "rango": resumen(en_rango),
        })
    grupos_total = _por_semana(todas, lunes)
    return {
        "filas": filas,
        "total": {"celdas": [resumen(grupos_total[l]) for l in lunes], "rango": resumen(todas)},
    }


def etiqueta_semana(lunes):
    meses = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
    return f"{lunes.day} {meses[lunes.month - 1]}"


def hoy():
    return datetime.now(ZONA).date()


def es_semana_en_curso(lunes, referencia=None):
    referencia = referencia or hoy()
    return lunes <= referencia < lunes + timedelta(days=7)
