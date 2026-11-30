"""Datos y geometría de los gráficos del Panel de auditorías (SVG y barras dibujados en el servidor)."""

from datetime import datetime

from utils.auditoria_chats_motor import (
    ESTADOS_AUDITADOS,
    _lunes_local,
    _media,
    _normalizar_nombre,
    estado_efectivo,
    qa_efectivo,
)
from utils.auditoria_chats_rubrica import CORTE_APROBADO, ESTADOS_QA
from utils.chatwoot_reportes import _obtener_timezone

MAX_AGENTES = 10
MAX_PERIODOS_CSAT = 8

# Lienzo de los gráficos de líneas (unidades del viewBox).
ANCHO, ALTO = 640, 240
MARGEN = {"izq": 44, "der": 20, "arr": 16, "aba": 30}


def _fecha_corta(valor):
    try:
        return datetime.fromisoformat(str(valor)[:10]).strftime("%d/%m")
    except ValueError:
        return str(valor or "")


def _auditados(chats):
    return [c for c in chats if c.get("estado") in ESTADOS_AUDITADOS and qa_efectivo(c) is not None]


def kpis_chats(chats):
    auditados = _auditados(chats)
    estados = {clave: 0 for clave in ESTADOS_QA}
    for chat in auditados:
        estado = estado_efectivo(chat)
        if estado in estados:
            estados[estado] += 1
    total = len(auditados)
    return {
        "chats": total,
        "qa_media": _media(qa_efectivo(c) for c in auditados),
        "pct_aprobados": round(estados["aprobado"] * 100 / total, 1) if total else None,
        "estados": [
            {"clave": clave, "etiqueta": ESTADOS_QA[clave], "valor": valor,
             "pct": round(valor * 100 / total, 1) if total else 0}
            for clave, valor in estados.items()
        ],
    }


def qa_por_semana(chats, tz_name):
    tz = _obtener_timezone(tz_name)
    grupos = {}
    for chat in _auditados(chats):
        if chat.get("conversacion_fecha"):
            grupos.setdefault(_lunes_local(chat["conversacion_fecha"], tz), []).append(chat)
    return [
        {"etiqueta": _fecha_corta(lunes.isoformat()), "semana": lunes.isoformat(), "chats": len(grupo),
         "valor": _media(qa_efectivo(c) for c in grupo)}
        for lunes, grupo in sorted(grupos.items())
    ]


def qa_por_agente(chats, maximo=MAX_AGENTES):
    grupos = {}
    for chat in _auditados(chats):
        grupos.setdefault(chat.get("agente_id"), []).append(chat)
    filas = [
        {"nombre": grupo[0].get("agente_nombre") or "Sin nombre", "chats": len(grupo),
         "valor": _media(qa_efectivo(c) for c in grupo)}
        for grupo in grupos.values()
    ]
    filas.sort(key=lambda f: (-(f["valor"] or 0), _normalizar_nombre(f["nombre"])))
    for fila in filas:
        fila["pct"] = max(0, min(100, fila["valor"] or 0))
        fila["aprobado"] = (fila["valor"] or 0) >= CORTE_APROBADO
    return filas[:maximo]


def _numero(valor):
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


def periodos_csat(periodos, maximo=MAX_PERIODOS_CSAT):
    """Últimos períodos guardados, del más viejo al más nuevo, con los negativos por decisión."""
    filas = []
    for p in sorted(periodos, key=lambda p: str(p.get("fecha_fin") or ""))[-maximo:]:
        total = int(p.get("negativos_total") or 0)
        excluidos = int(p.get("negativos_excluidos") or 0)
        pendientes = int(p.get("negativos_pendientes") or 0)
        filas.append({
            "etiqueta": _fecha_corta(p.get("fecha_inicio")),
            "rango": f"{_fecha_corta(p.get('fecha_inicio'))} – {_fecha_corta(p.get('fecha_fin'))}",
            "csat_real": _numero(p.get("csat_real")),
            "csat_ajustado": _numero(p.get("csat_ajustado")),
            "total": total,
            "excluidos": excluidos,
            "pendientes": pendientes,
            "cuentan": max(0, total - excluidos - pendientes),
        })
    tope = max((f["total"] for f in filas), default=0) or 1
    for fila in filas:
        fila["segmentos"] = [
            {"clave": clave, "etiqueta": etiqueta, "valor": fila[clave], "ancho": round(fila[clave] * 100 / tope, 2)}
            for clave, etiqueta in (("cuentan", "Cuentan para el agente"), ("excluidos", "Excluidos"),
                                    ("pendientes", "Pendientes"))
            if fila[clave]
        ]
    return filas


def _rango_y(valores):
    """Escala que no aplasta la línea: de una decena por debajo del mínimo hasta 100."""
    valores = [v for v in valores if v is not None]
    if not valores:
        return 0, 100
    minimo = max(0, int(min(valores) // 10) * 10 - 10)
    return (minimo if minimo < 100 else 90), 100


def grafico_lineas(etiquetas, series, y_min=None, y_max=None):
    """Geometría SVG de un gráfico de líneas con varias series sobre el mismo eje (0–100 por defecto).

    `series`: lista de {"clave", "nombre", "valores"} con un valor (o None) por etiqueta.
    `y_min`/`y_max` fijan la escala (p. ej. −100 a 100 para NPS); si faltan, se calcula como siempre.
    """
    if not etiquetas:
        return None
    if y_min is None or y_max is None:
        y_min, y_max = _rango_y(v for s in series for v in s["valores"])
    ancho_util = ANCHO - MARGEN["izq"] - MARGEN["der"]
    alto_util = ALTO - MARGEN["arr"] - MARGEN["aba"]
    paso = ancho_util / max(1, len(etiquetas) - 1)

    def x(i):
        return round(MARGEN["izq"] + (i * paso if len(etiquetas) > 1 else ancho_util / 2), 1)

    def y(valor):
        return round(MARGEN["arr"] + (y_max - valor) * alto_util / (y_max - y_min), 1)

    lineas = []
    for serie in series:
        puntos = [
            {"x": x(i), "y": y(v), "valor": v, "etiqueta": etiquetas[i]}
            for i, v in enumerate(serie["valores"]) if v is not None
        ]
        trazo = " ".join(f"{'M' if n == 0 else 'L'}{p['x']},{p['y']}" for n, p in enumerate(puntos))
        lineas.append(dict(serie, puntos=puntos, trazo=trazo, ultimo=puntos[-1] if puntos else None))

    # Etiquetas del último valor: si dos quedan encimadas, la de abajo pasa debajo de su punto.
    ultimos = sorted((l["ultimo"] for l in lineas if l["ultimo"]), key=lambda p: p["y"])
    for arriba, abajo in zip(ultimos, ultimos[1:]):
        abajo["y_texto"] = abajo["y"] + 20 if abajo["y"] - arriba["y"] < 16 else abajo["y"] - 10
    if ultimos:
        ultimos[0]["y_texto"] = ultimos[0]["y"] - 10

    paso_y = 10 if y_max - y_min <= 50 else (20 if y_max - y_min <= 100 else 50)
    marcas_y = [{"valor": v, "y": y(v)} for v in range(y_min, y_max + 1, paso_y)]
    cada = max(1, round(len(etiquetas) / 8))
    marcas_x = [{"x": x(i), "texto": e} for i, e in enumerate(etiquetas) if i % cada == 0 or i == len(etiquetas) - 1]
    return {
        "ancho": ANCHO, "alto": ALTO, "izq": MARGEN["izq"], "der": ANCHO - MARGEN["der"],
        "base": ALTO - MARGEN["aba"], "lineas": lineas, "marcas_y": marcas_y, "marcas_x": marcas_x,
    }


def construir_dashboard(chats, periodos, tz_name):
    semanas = qa_por_semana(chats, tz_name)
    csat = periodos_csat(periodos)
    return {
        "kpis": kpis_chats(chats),
        "semanas": semanas,
        "grafico_qa": grafico_lineas(
            [s["etiqueta"] for s in semanas],
            [{"clave": "qa", "nombre": "QA promedio", "valores": [s["valor"] for s in semanas]}],
        ),
        "agentes": qa_por_agente(chats),
        "csat": csat,
        "grafico_csat": grafico_lineas(
            [p["etiqueta"] for p in csat],
            [
                {"clave": "real", "nombre": "CSAT real", "valores": [p["csat_real"] for p in csat]},
                {"clave": "ajustado", "nombre": "CSAT ajustado", "valores": [p["csat_ajustado"] for p in csat]},
            ],
        ),
        "csat_ultimo": csat[-1] if csat else None,
    }
