"""Datos y geometría de los gráficos del Panel de auditorías (SVG y barras dibujados en el servidor)."""

import math
from datetime import datetime

from utils.auditoria_chats_motor import (
    ESTADOS_AUDITADOS,
    _lunes_local,
    _media,
    _normalizar_nombre,
    estado_efectivo,
    qa_consolidado,
    qa_efectivo,
)
from utils.auditoria_pauta import CLASES_TONO, PAUTA_QA
from utils.chatwoot_reportes import _obtener_timezone

MAX_AGENTES = 10
MAX_PORCIONES = 5  # agentes con color propio en la torta; el resto va en «Otros»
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


def _pauta(chat, pautas):
    """Pauta del lote del chat (QA-1.1 o la rúbrica del manual con que se auditó)."""
    return (pautas or {}).get(chat.get("batch_id")) or PAUTA_QA


ORDEN_CLASES = list(CLASES_TONO.values())


def kpis_chats(chats, pautas=None):
    """KPIs y reparto de estados. Cada chat usa las etiquetas de su pauta; el color sale del tono del estado."""
    auditados = _auditados(chats)
    conteo, buenos = {}, 0
    for chat in auditados:
        pauta, estado = _pauta(chat, pautas), estado_efectivo(chat)
        if not estado:
            continue
        clave = (pauta.etiqueta_estado(estado) or estado, pauta.clase(estado))
        orden = list(pauta.estados).index(estado) if estado in pauta.estados else len(pauta.estados)
        conteo.setdefault(clave, [0, orden])[0] += 1
        buenos += pauta.tono(estado) == "bueno"
    total = len(auditados)
    return {
        "chats": total,
        "qa_media": _media(qa_consolidado(c) for c in auditados),
        "pct_aprobados": round(buenos * 100 / total, 1) if total else None,
        "estados": [
            {"clave": clase, "etiqueta": etiqueta, "valor": valor,
             "pct": round(valor * 100 / total, 1) if total else 0}
            for (etiqueta, clase), (valor, _) in sorted(
                conteo.items(), key=lambda kv: (ORDEN_CLASES.index(kv[0][1]), kv[1][1])
            )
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
         "valor": _media(qa_consolidado(c) for c in grupo)}
        for lunes, grupo in sorted(grupos.items())
    ]


def qa_por_agente(chats, maximo=MAX_AGENTES, corte=PAUTA_QA.corte):
    grupos = {}
    for chat in _auditados(chats):
        grupos.setdefault(chat.get("agente_id"), []).append(chat)
    filas = [
        {"nombre": grupo[0].get("agente_nombre") or "Sin nombre", "chats": len(grupo),
         "valor": _media(qa_consolidado(c) for c in grupo)}
        for grupo in grupos.values()
    ]
    filas = [f for f in filas if f["valor"] is not None]  # solo notas provisionales: fuera del ranking
    filas.sort(key=lambda f: (-(f["valor"] or 0), _normalizar_nombre(f["nombre"])))
    for fila in filas:
        fila["pct"] = max(0, min(100, fila["valor"] or 0))
        fila["aprobado"] = corte is not None and (fila["valor"] or 0) >= corte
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


def _porcion(desde, hasta, radio=90, centro=100):
    """Trazo SVG de una porción de torta entre dos fracciones (0–1) de la vuelta, empezando arriba."""
    if hasta - desde >= 0.9999:
        return None  # vuelta completa: se dibuja como círculo

    def punto(fraccion):
        angulo = 2 * math.pi * fraccion - math.pi / 2
        return round(centro + radio * math.cos(angulo), 2), round(centro + radio * math.sin(angulo), 2)

    (x1, y1), (x2, y2) = punto(desde), punto(hasta)
    grande = 1 if hasta - desde > 0.5 else 0
    return f"M{centro},{centro} L{x1},{y1} A{radio},{radio} 0 {grande} 1 {x2},{y2} Z"


def chats_por_agente(chats, maximo=MAX_PORCIONES):
    """Reparto de los chats auditados entre agentes para la torta: los `maximo` con más chats y «Otros»."""
    grupos = {}
    for chat in _auditados(chats):
        grupo = grupos.setdefault(chat.get("agente_id"), {"nombre": chat.get("agente_nombre") or "Sin nombre", "chats": 0})
        grupo["chats"] += 1
    filas = sorted(grupos.values(), key=lambda f: (-f["chats"], _normalizar_nombre(f["nombre"])))
    total = sum(f["chats"] for f in filas)
    if len(filas) > maximo:
        resto = filas[maximo:]
        otros = f"Otros ({len(resto)} agente{'s' if len(resto) > 1 else ''})"
        filas = filas[:maximo] + [{"nombre": otros, "chats": sum(f["chats"] for f in resto),
                                   "otros": True}]
    porciones, acumulado = [], 0
    for indice, fila in enumerate(filas):
        desde, acumulado = acumulado, acumulado + fila["chats"]
        porciones.append({
            "nombre": fila["nombre"], "chats": fila["chats"],
            "pct": round(fila["chats"] * 100 / total, 1),
            "clase": "otros" if fila.get("otros") else f"cat-{indice + 1}",
            "trazo": _porcion(desde / total, acumulado / total),
        })
    return {"total": total, "porciones": porciones}


# Tono del estado del chat → (clave, etiqueta) para el resultado por agente; el color es el del tono.
RESULTADOS_TONO = (("bueno", "Positivos"), ("medio", "Intermedios"), ("malo", "Negativos"), ("neutro", "Sin nota final"))


def resultados_por_agente(chats, pautas=None, maximo=MAX_AGENTES):
    """Chats de cada agente por resultado (positivos, intermedios, negativos, sin nota final).

    La barra de cada agente mide sus chats frente al agente con más chats; los segmentos son su reparto."""
    grupos = {}
    for chat in _auditados(chats):
        estado = estado_efectivo(chat)
        tono = _pauta(chat, pautas).tono(estado) if estado else "neutro"
        grupo = grupos.setdefault(chat.get("agente_id"), {
            "nombre": chat.get("agente_nombre") or "Sin nombre", "total": 0, **{t: 0 for t, _ in RESULTADOS_TONO}})
        grupo[tono] += 1
        grupo["total"] += 1
    filas = sorted(grupos.values(), key=lambda f: (-f["total"], _normalizar_nombre(f["nombre"])))[:maximo]
    tope = max((f["total"] for f in filas), default=0) or 1
    for fila in filas:
        fila["segmentos"] = [
            {"clave": CLASES_TONO[tono], "etiqueta": etiqueta, "valor": fila[tono],
             "pct": round(fila[tono] * 100 / fila["total"], 1), "ancho": round(fila[tono] * 100 / tope, 2)}
            for tono, etiqueta in RESULTADOS_TONO if fila[tono]
        ]
    return filas


def criterios_de_chats(chats, pautas=None):
    """Criterios (nombre de la pauta) con que se auditaron los chats: [{"nombre", "chats", "pauta"}]."""
    por_nombre = {}
    for chat in _auditados(chats):
        pauta = _pauta(chat, pautas)
        item = por_nombre.setdefault(pauta.nombre, {"nombre": pauta.nombre, "chats": 0, "pauta": pauta})
        item["chats"] += 1
    return sorted(por_nombre.values(), key=lambda c: -c["chats"])


def construir_dashboard(chats, periodos, tz_name, pautas=None, pauta_activa=PAUTA_QA, criterio=None):
    """`pautas`: pauta de cada lote (id → Pauta); `pauta_activa`: la del manual activo.

    Las notas de criterios distintos no se mezclan: los gráficos de chats muestran un solo criterio, el pedido
    (`criterio`), el activo si tiene chats o, si no, el que más chats tiene."""
    criterios = criterios_de_chats(chats, pautas)
    nombres = [c["nombre"] for c in criterios]
    elegido = next((n for n in (criterio, pauta_activa.nombre) if n in nombres), nombres[0] if nombres else None)
    pauta_elegida = next((c["pauta"] for c in criterios if c["nombre"] == elegido), pauta_activa)
    chats = [c for c in chats if _pauta(c, pautas).nombre == elegido] if elegido else []
    semanas = qa_por_semana(chats, tz_name)
    csat = periodos_csat(periodos)
    return {
        "corte": pauta_elegida.corte,
        "pauta_activa": pauta_activa,
        "pauta_criterio": pauta_elegida,
        "criterio": elegido,
        "criterios": [{"nombre": c["nombre"], "chats": c["chats"]} for c in criterios],
        "kpis": kpis_chats(chats, pautas),
        "semanas": semanas,
        "grafico_qa": grafico_lineas(
            [s["etiqueta"] for s in semanas],
            [{"clave": "qa", "nombre": "QA promedio", "valores": [s["valor"] for s in semanas]}],
        ),
        "agentes": qa_por_agente(chats, corte=pauta_elegida.corte),
        "reparto_agentes": chats_por_agente(chats),
        "resultados_agentes": resultados_por_agente(chats, pautas),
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
