"""Comentarios de NPS: lista filtrable por sistema y sección «Voz del usuario» del informe ejecutivo."""

import unicodedata
from datetime import datetime

from utils import nps_calculo
from utils.auditoria_chats_transcripcion import anonimizar

TAMANO_PAGINA = 50
CATEGORIAS = {"detractor": "Detractor", "pasivo": "Pasivo", "promotor": "Promotor"}
# Pestañas de la página y partes de «Voz del usuario» en el informe. Es solo una forma de leer los
# comentarios: no cambia el cálculo del NPS (detractor 0–6, pasivo 7–8, promotor 9–10).
GRUPOS_PUNTAJE = {
    "bajo": "Puntaje bajo (0–7)",
    "alto": "Puntaje alto (8–10)",
}
PUNTAJE_ALTO_DESDE = 8
TIPO_DEFECTO = "bajo"
ORDEN_CATEGORIA = {"detractor": 0, "pasivo": 1, "promotor": 2}


def normalizar_texto(texto):
    """Minúsculas y sin acentos, para buscar «cobro» y encontrar «Cobró»."""
    descompuesto = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in descompuesto if not unicodedata.combining(c)).casefold()


def grupo_de(puntaje):
    """«bajo» (0–7) o «alto» (8–10); None si no hay puntaje."""
    if puntaje is None:
        return None
    return "alto" if puntaje >= PUNTAJE_ALTO_DESDE else "bajo"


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
                "id": r.get("id") or "",
                "sistema": clave,
                "sistema_nombre": nombres.get(clave, clave),
                "puntaje": r.get("puntaje"),
                "categoria": nps_calculo.categoria(r.get("puntaje")) or "",
                "grupo": grupo_de(r.get("puntaje")) or "",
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


def conteo_por_grupo(filas):
    """Cuántos comentarios hay de cada grupo de puntaje (para el contador de cada pestaña)."""
    return {grupo: sum(1 for f in filas if f["grupo"] == grupo) for grupo in GRUPOS_PUNTAJE}


def anexo_por_puntaje(por_sistema, desde_ms, hasta_ms, nombres):
    """Todos los comentarios del periodo, separados en puntaje bajo (0–7) y alto (8–10), y por sistema.

    Se guarda con el informe. Incluye el teléfono de cada usuario (no su nombre); los datos de contacto
    escritos dentro del comentario se ocultan. Sin tope: aparecen todos los comentarios del periodo.
    """
    partes = []
    for grupo, titulo in GRUPOS_PUNTAJE.items():
        bloques = []
        for clave, datos in por_sistema.items():
            en_periodo = [
                r for r in datos.get("respuestas") or []
                if r.get("creado_ms") is not None and desde_ms <= r["creado_ms"] <= hasta_ms
            ]
            del_grupo = [r for r in en_periodo if _comentario(r) and grupo_de(r.get("puntaje")) == grupo]
            if not del_grupo:
                continue
            del_grupo.sort(key=lambda r: (r["puntaje"], -r["creado_ms"]))  # los más bajos primero
            bloques.append({
                "clave": clave,
                "nombre": nombres.get(clave, clave),
                "comentarios": len(del_grupo),
                "filas": [
                    {
                        "puntaje": int(r["puntaje"]),
                        "categoria": nps_calculo.categoria(r["puntaje"]),
                        "telefono": r.get("telefono") or "",
                        "texto": anonimizar(_comentario(r)),
                        "fecha": datetime.fromtimestamp(r["creado_ms"] / 1000, nps_calculo.ZONA).strftime("%d/%m"),
                    }
                    for r in del_grupo
                ],
            })
        bloques.sort(key=lambda b: b["comentarios"], reverse=True)
        partes.append({
            "grupo": grupo,
            "titulo": titulo,
            "comentarios": sum(b["comentarios"] for b in bloques),
            "bloques": bloques,
        })
    return partes
