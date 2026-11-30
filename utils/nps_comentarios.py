"""Comentarios de NPS: lista filtrable por sistema y anexo anonimizado del informe ejecutivo."""

import unicodedata
from datetime import datetime

from utils import nps_calculo
from utils.auditoria_chats_transcripcion import anonimizar

TAMANO_PAGINA = 50
TOPE_ANEXO = 150
CATEGORIAS = {"detractor": "Detractor", "pasivo": "Pasivo", "promotor": "Promotor"}
FILTROS_TIPO = {"todos": "Todos", "detractor": "Detractores", "pasivo": "Pasivos", "promotor": "Promotores"}
ORDEN_CATEGORIA = {"detractor": 0, "pasivo": 1, "promotor": 2}


def normalizar_texto(texto):
    """Minúsculas y sin acentos, para buscar «cobro» y encontrar «Cobró»."""
    descompuesto = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in descompuesto if not unicodedata.combining(c)).casefold()


def _comentario(respuesta):
    return (respuesta.get("comentario") or "").strip()


def _fecha(creado_ms):
    if creado_ms is None:
        return ""
    return datetime.fromtimestamp(creado_ms / 1000, nps_calculo.ZONA).strftime("%d/%m/%Y %H:%M")


def con_comentario(por_sistema, nombres):
    filas = []
    for clave, datos in por_sistema.items():
        for r in datos.get("respuestas") or []:
            texto = _comentario(r)
            if not texto:
                continue
            filas.append({
                "sistema": clave,
                "sistema_nombre": nombres.get(clave, clave),
                "puntaje": r.get("puntaje"),
                "categoria": nps_calculo.categoria(r.get("puntaje")) or "",
                "comentario": texto,
                "nombre": r.get("nombre") or "",
                "telefono": r.get("telefono") or "",
                "creado_ms": r.get("creado_ms"),
                "fecha": _fecha(r.get("creado_ms")),
            })
    filas.sort(key=lambda f: f["creado_ms"] or 0, reverse=True)
    return filas


def resumen_por_sistema(por_sistema, nombres):
    resumen = []
    for clave, datos in por_sistema.items():
        respuestas = datos.get("respuestas") or []
        comentarios = sum(1 for r in respuestas if _comentario(r))
        resumen.append({
            "clave": clave,
            "nombre": nombres.get(clave, clave),
            "respuestas": len(respuestas),
            "comentarios": comentarios,
            "pct": round(comentarios / len(respuestas) * 100) if respuestas else None,
            "error": datos.get("error") or "",
        })
    return resumen


def filtrar(filas, sistema="", semana=None, categoria="todos", texto=""):
    buscado = normalizar_texto(texto).strip()
    resultado = []
    for f in filas:
        if sistema and f["sistema"] != sistema:
            continue
        if semana and (f["creado_ms"] is None or nps_calculo.lunes_de(f["creado_ms"]) != semana):
            continue
        if categoria and categoria != "todos" and f["categoria"] != categoria:
            continue
        if buscado and buscado not in normalizar_texto(f["comentario"]):
            continue
        resultado.append(f)
    return resultado


def paginar(filas, pagina, tamano=TAMANO_PAGINA):
    total_paginas = max(1, -(-len(filas) // tamano))
    try:
        pagina = int(pagina)
    except (TypeError, ValueError):
        pagina = 1
    pagina = min(max(1, pagina), total_paginas)
    inicio = (pagina - 1) * tamano
    return filas[inicio : inicio + tamano], pagina, total_paginas


def anexo_informe(por_sistema, desde_ms, hasta_ms, nombres, tope=TOPE_ANEXO):
    """Comentarios del periodo por sistema, sin datos personales, para guardar con el informe."""
    anexo = []
    for clave, datos in por_sistema.items():
        en_periodo = [
            r for r in datos.get("respuestas") or []
            if r.get("creado_ms") is not None and desde_ms <= r["creado_ms"] <= hasta_ms
        ]
        con_texto = [r for r in en_periodo if _comentario(r) and nps_calculo.categoria(r.get("puntaje"))]
        if not con_texto:
            continue
        con_texto.sort(key=lambda r: (ORDEN_CATEGORIA[nps_calculo.categoria(r["puntaje"])], -r["creado_ms"]))
        anexo.append({
            "clave": clave,
            "nombre": nombres.get(clave, clave),
            "respuestas": len(en_periodo),
            "comentarios": len(con_texto),
            "omitidos": max(0, len(con_texto) - tope),
            "filas": [
                {
                    "puntaje": int(r["puntaje"]),
                    "categoria": nps_calculo.categoria(r["puntaje"]),
                    "texto": anonimizar(_comentario(r)),
                    "fecha": datetime.fromtimestamp(r["creado_ms"] / 1000, nps_calculo.ZONA).strftime("%d/%m"),
                }
                for r in con_texto[:tope]
            ],
        })
    return anexo
