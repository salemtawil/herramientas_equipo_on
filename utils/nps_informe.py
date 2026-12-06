"""Informe ejecutivo de NPS: periodos, números, comentarios para la IA, prompt y validación.

Todos los números los calcula la app; la IA solo redacta la lectura ejecutiva.
"""

import calendar
import json
from datetime import date, datetime, timedelta

from utils import nps_calculo, nps_periodo, nps_sugerencias
from utils.auditoria_chats_transcripcion import anonimizar

TIPOS = {"semanal": "Semanal", "mensual": "Mensual", "personalizado": "Personalizado"}
TIPOS_FIJOS = ("semanal", "mensual")
MAX_SEMANAS_TENDENCIA_PERSONALIZADO = 26
PERIODOS_ELEGIBLES = {"semanal": 12, "mensual": 6}
PERIODOS_TENDENCIA = {"semanal": 8, "mensual": 6}
MAX_COMENTARIOS = 400
MAX_LARGO_COMENTARIO = 300
MAX_TEXTO = 1000
ORDEN_CATEGORIA = {"detractor": 0, "pasivo": 1, "promotor": 2}
ESTADOS_SISTEMA = {"estable": "Estable", "atencion": "Requiere atención", "riesgo": "En riesgo"}
NIVELES_RIESGO = {"alto": "Alto", "medio": "Medio", "bajo": "Bajo"}
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]

SISTEMA_IA = (
    "Eres un analista senior de experiencia de cliente que redacta informes ejecutivos para la dirección. "
    "Respondes solo con JSON válido, en español, con frases cortas y concretas."
)

CRITERIO_BASE = """Objetivo: dar a dirección una lectura clara de cómo va la satisfacción (NPS) de cada sistema, hacia dónde va y qué riesgos hay.

Cómo evaluar:
- Usa solo los números entregados; no recalcules ni inventes cifras.
- Considera RIESGO: una caída de 10 puntos o más frente al periodo anterior, un NPS negativo, detractores que aumentan dos periodos seguidos, o una misma queja repetida en varios comentarios.
- Considera ATENCIÓN: caídas de 5 a 9 puntos, o una queja nueva que aparece en varios comentarios aunque el NPS se mantenga.
- Considera ESTABLE: NPS sin cambios relevantes y sin quejas repetidas.
- Si un sistema tiene menos de 5 respuestas en el periodo, dilo y no saques conclusiones fuertes de él.
- No atribuyas causas sin evidencia en los comentarios; si es una hipótesis, dilo.
- Agrupa los comentarios de detractores por tema (por ejemplo: cobros, pagos, fallas de la app, soporte, tiempos) y cita un ejemplo representativo.

Tono: ejecutivo, directo, sin tecnicismos. Prioriza lo que dirección debe decidir o vigilar."""


# ---------------------------------------------------------------------------
# Periodos
# ---------------------------------------------------------------------------


def _hoy(ahora=None):
    return (ahora or datetime.now(nps_calculo.ZONA)).astimezone(nps_calculo.ZONA).date()


def _fin(tipo, inicio, fin=None):
    if tipo == "personalizado":
        return fin
    if tipo == "semanal":
        return inicio + timedelta(days=6)
    return date(inicio.year, inicio.month, calendar.monthrange(inicio.year, inicio.month)[1])


def _mes_anterior(inicio):
    return date(inicio.year - 1, 12, 1) if inicio.month == 1 else date(inicio.year, inicio.month - 1, 1)


def etiqueta(tipo, inicio, fin=None):
    if tipo == "personalizado":
        return nps_periodo.etiqueta(inicio, fin)
    if tipo == "semanal":
        fin = _fin(tipo, inicio)
        return f"Semana del {inicio.day} {MESES[inicio.month - 1][:3]} al {fin.day} {MESES[fin.month - 1][:3]} {fin.year}"
    return f"{MESES[inicio.month - 1].capitalize()} {inicio.year}"


def etiqueta_corta(tipo, inicio):
    return nps_calculo.etiqueta_semana(inicio) if tipo == "semanal" else f"{MESES[inicio.month - 1][:3]} {inicio.year % 100:02d}"


def periodo_anterior(tipo, inicio, fin=None):
    if tipo == "personalizado":  # mismo largo, justo antes
        dias = (fin - inicio).days + 1
        return inicio - timedelta(days=dias), inicio - timedelta(days=1)
    previo = inicio - timedelta(weeks=1) if tipo == "semanal" else _mes_anterior(inicio)
    return previo, _fin(tipo, previo)


def periodos_disponibles(tipo, ahora=None):
    """Periodos completos elegibles, del más reciente al más antiguo."""
    hoy = _hoy(ahora)
    if tipo == "semanal":
        inicio = hoy - timedelta(days=hoy.weekday()) - timedelta(weeks=1)
    else:
        inicio = _mes_anterior(date(hoy.year, hoy.month, 1))
    periodos = []
    for _ in range(PERIODOS_ELEGIBLES[tipo]):
        periodos.append({"inicio": inicio, "fin": _fin(tipo, inicio), "etiqueta": etiqueta(tipo, inicio)})
        inicio = periodo_anterior(tipo, inicio)[0]
    return periodos


def serie_tendencia(tipo, inicio, fin=None):
    """Periodos de la tendencia, del más antiguo al actual (incluido).

    Personalizado: las semanas del rango, recortadas a sus bordes (como máximo las últimas 26).
    """
    if tipo == "personalizado":
        semanas = nps_periodo.lunes_del_rango(inicio, fin)[-MAX_SEMANAS_TENDENCIA_PERSONALIZADO:]
        return [
            (max(l, inicio), min(l + timedelta(days=6), fin), nps_calculo.etiqueta_semana(max(l, inicio)))
            for l in semanas
        ]
    serie, actual = [], inicio
    for _ in range(PERIODOS_TENDENCIA[tipo]):
        serie.append((actual, _fin(tipo, actual), etiqueta_corta(tipo, actual)))
        actual = periodo_anterior(tipo, actual)[0]
    return list(reversed(serie))


def rango_ms(inicio, fin):
    desde = datetime.combine(inicio, datetime.min.time(), nps_calculo.ZONA)
    hasta = datetime.combine(fin + timedelta(days=1), datetime.min.time(), nps_calculo.ZONA)
    return int(desde.timestamp() * 1000), int(hasta.timestamp() * 1000) - 1


def rango_total_ms(tipo, inicio, fin=None):
    """Rango a pedir al multiadmin: cubre la tendencia, el periodo y su periodo anterior."""
    serie = serie_tendencia(tipo, inicio, fin)
    desde = min(serie[0][0], periodo_anterior(tipo, inicio, fin)[0])
    return rango_ms(desde, serie[-1][1])


# ---------------------------------------------------------------------------
# Números
# ---------------------------------------------------------------------------


def _en_rango(respuestas, desde_ms, hasta_ms):
    return [r for r in respuestas if r.get("creado_ms") is not None and desde_ms <= r["creado_ms"] <= hasta_ms]


def _variacion(actual, anterior):
    if actual["nps_decimal"] is None or anterior["nps_decimal"] is None:
        return None
    return round(actual["nps_decimal"] - anterior["nps_decimal"], 2)


def _bloque(respuestas, tipo, inicio, serie, fin=None):
    actual = nps_calculo.resumen(_en_rango(respuestas, *rango_ms(inicio, _fin(tipo, inicio, fin))))
    anterior = nps_calculo.resumen(_en_rango(respuestas, *rango_ms(*periodo_anterior(tipo, inicio, fin))))
    resumenes = [nps_calculo.resumen(_en_rango(respuestas, *rango_ms(i, f))) for i, f, _ in serie]
    return {
        "actual": actual,
        "anterior": anterior,
        "variacion": _variacion(actual, anterior),
        "tendencia": [r["nps_decimal"] for r in resumenes],
        "tendencia_respuestas": [r["con_puntaje"] for r in resumenes],
    }


def construir_datos(tipo, inicio, por_sistema, nombres, fin=None):
    fin = _fin(tipo, inicio, fin)
    serie = serie_tendencia(tipo, inicio, fin)
    sistemas, todas = [], []
    for clave, datos in por_sistema.items():
        respuestas = datos.get("respuestas") or []
        todas.extend(respuestas)
        sistemas.append(dict(_bloque(respuestas, tipo, inicio, serie, fin), clave=clave, nombre=nombres.get(clave, clave),
                             error=datos.get("error") or ""))
    return {
        "tipo": tipo,
        "periodo": {"inicio": inicio.isoformat(), "fin": fin.isoformat(), "etiqueta": etiqueta(tipo, inicio, fin)},
        "periodo_anterior": etiqueta(tipo, *periodo_anterior(tipo, inicio, fin))
        if tipo == "personalizado" else etiqueta(tipo, periodo_anterior(tipo, inicio)[0]),
        "etiquetas_tendencia": [e for _, _, e in serie],
        "sistemas": sistemas,
        "total": _bloque(todas, tipo, inicio, serie, fin),
    }


# ---------------------------------------------------------------------------
# Comentarios y prompt
# ---------------------------------------------------------------------------


def seleccionar_comentarios(por_sistema, desde_ms, hasta_ms, nombres):
    candidatos = []
    for clave, datos in por_sistema.items():
        for r in _en_rango(datos.get("respuestas") or [], desde_ms, hasta_ms):
            texto = (r.get("comentario") or "").strip()
            categoria = nps_calculo.categoria(r.get("puntaje"))
            if not texto or not categoria:
                continue
            sugerencia = nps_sugerencias.es_sugerencia(texto)
            candidatos.append({
                "sistema": nombres.get(clave, clave),
                "categoria": categoria,
                "puntaje": int(r["puntaje"]),
                "texto": anonimizar(texto)[:MAX_LARGO_COMENTARIO],
                "sugerencia": sugerencia,
                # Las posibles sugerencias van primero (de cualquier puntaje), luego detractores, pasivos, promotores.
                "_orden": (0 if sugerencia else 1, ORDEN_CATEGORIA[categoria], r["puntaje"], -(r["creado_ms"] or 0)),
            })
    candidatos.sort(key=lambda c: c["_orden"])
    return [{k: v for k, v in c.items() if k != "_orden"} for c in candidatos[:MAX_COMENTARIOS]]


def _numeros_para_ia(datos):
    def bloque(b):
        return {
            "nps_actual": b["actual"]["nps_decimal"], "nps_anterior": b["anterior"]["nps_decimal"],
            "variacion": b["variacion"],
            "respuestas": b["actual"]["con_puntaje"], "promotores": b["actual"]["promotores"],
            "pasivos": b["actual"]["pasivos"], "detractores": b["actual"]["detractores"],
            "detractores_anterior": b["anterior"]["detractores"], "tendencia_nps": b["tendencia"],
        }

    return {
        "tipo": datos["tipo"],
        "periodo": datos["periodo"]["etiqueta"],
        "periodo_anterior": datos["periodo_anterior"],
        "etiquetas_tendencia": datos["etiquetas_tendencia"],
        "total": bloque(datos["total"]),
        "sistemas": [
            dict(bloque(s), clave=s["clave"], nombre=s["nombre"], **({"error": "sin datos: " + s["error"]} if s["error"] else {}))
            for s in datos["sistemas"]
        ],
    }


def construir_prompt(criterio, datos, comentarios):
    lineas = [
        f"[{c['sistema']} · {c['categoria']} · {c['puntaje']}/10{' · posible sugerencia' if c.get('sugerencia') else ''}] {c['texto']}"
        for c in comentarios
    ]
    return "\n\n".join([
        "CRITERIO DEL EQUIPO (síguelo al evaluar):\n" + criterio.strip(),
        "DEFINICIONES: NPS = % promotores (9-10) − % detractores (0-6), de −100 a 100. "
        f"Un sistema con menos de {nps_calculo.MINIMO_CONFIABLE} respuestas es poco confiable.",
        "NÚMEROS CALCULADOS POR LA APP (no los cambies):\n" + json.dumps(_numeros_para_ia(datos), ensure_ascii=False),
        f"COMENTARIOS DEL PERIODO ({len(comentarios)}, anonimizados; primero los que parecen sugerencias, luego detractores):\n"
        + ("\n".join(lineas) if lineas else "No hubo comentarios en el periodo."),
        "RESPONDE SOLO CON ESTE JSON:\n"
        '{"resumen_ejecutivo": ["3 a 5 frases"], '
        '"sistemas": [{"clave": "clave del sistema", "estado": "estable|atencion|riesgo", "lectura": "1-2 frases", "temas": ["tema"]}], '
        '"riesgos": [{"sistema": "clave o general", "nivel": "alto|medio|bajo", "descripcion": "...", "evidencia": "...", "recomendacion": "..."}], '
        '"temas_detractores": [{"tema": "...", "menciones": 0, "sistemas": ["clave"], "ejemplo": "cita breve"}], '
        '"sugerencias": [{"tema": "qué piden o proponen los usuarios", "menciones": 0, "sistemas": ["clave"], "ejemplo": "cita breve"}], '
        '"recomendaciones": ["acción concreta"]}\n'
        "Incluye en `sistemas` un elemento por cada clave de sistema con datos. "
        "En `sugerencias` pon solo lo que los usuarios proponen o piden (mejoras, funciones nuevas, cambios); "
        "no repitas quejas sin propuesta. Agrupa las parecidas y cuenta cuántos comentarios piden lo mismo.",
    ])


# ---------------------------------------------------------------------------
# Validación de la respuesta de la IA
# ---------------------------------------------------------------------------


def _txt(valor, maximo=MAX_TEXTO):
    return str(valor).strip()[:maximo] if isinstance(valor, (str, int, float)) and str(valor).strip() else ""


def _lista_txt(valor, maximo_items):
    return [t for t in (_txt(v) for v in (valor if isinstance(valor, list) else [])) if t][:maximo_items]


def _lista_dicts(valor):
    return [v for v in (valor if isinstance(valor, list) else []) if isinstance(v, dict)]


def validar_analisis(data, claves_validas):
    data = data if isinstance(data, dict) else {}
    sistemas = []
    for s in _lista_dicts(data.get("sistemas")):
        clave = _txt(s.get("clave"), 40)
        if clave not in claves_validas:
            continue
        estado = _txt(s.get("estado"), 20)
        sistemas.append({
            "clave": clave,
            "estado": estado if estado in ESTADOS_SISTEMA else "",
            "lectura": _txt(s.get("lectura")),
            "temas": _lista_txt(s.get("temas"), 6),
        })
    riesgos = []
    for r in _lista_dicts(data.get("riesgos")):
        nivel = _txt(r.get("nivel"), 10)
        sistema = _txt(r.get("sistema"), 40)
        riesgos.append({
            "sistema": sistema if sistema in claves_validas else "general",
            "nivel": nivel if nivel in NIVELES_RIESGO else "medio",
            "descripcion": _txt(r.get("descripcion")),
            "evidencia": _txt(r.get("evidencia")),
            "recomendacion": _txt(r.get("recomendacion")),
        })
    riesgos = [r for r in riesgos if r["descripcion"]]
    riesgos.sort(key=lambda r: list(NIVELES_RIESGO).index(r["nivel"]))
    def temas(lista):
        salida = []
        for t in _lista_dicts(lista):
            if not _txt(t.get("tema")):
                continue
            try:
                menciones = max(0, int(t.get("menciones") or 0))
            except (TypeError, ValueError):
                menciones = 0
            salida.append({
                "tema": _txt(t.get("tema"), 120),
                "menciones": menciones,
                "sistemas": [c for c in _lista_txt(t.get("sistemas"), 8) if c in claves_validas],
                "ejemplo": _txt(t.get("ejemplo"), 400),
            })
        return salida

    return {
        "resumen_ejecutivo": _lista_txt(data.get("resumen_ejecutivo"), 6),
        "sistemas": sistemas,
        "riesgos": riesgos[:12],
        "temas_detractores": temas(data.get("temas_detractores"))[:10],
        "sugerencias": temas(data.get("sugerencias"))[:12],
        "recomendaciones": _lista_txt(data.get("recomendaciones"), 8),
    }
