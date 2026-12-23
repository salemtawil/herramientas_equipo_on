import json
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, redirect, render_template, request, url_for

from tools.informe_semanal_cs import limpiar_texto
from utils.analisis_datos import (
    MAX_ARCHIVOS,
    MAX_TOTAL_BYTES,
    SECCIONES,
    analisis_a_markdown,
    construir_prompt,
    leer_archivos,
    muestra_texto,
    parsear_analisis,
    perfilar_tabla,
)
from utils.chatwoot_reportes import _timezone
from utils.errores import mensaje_error_publico
from utils.ia_chat import (
    IAConfigError,
    IARateLimitError,
    IARespuestaError,
    IATemporalError,
    completar_json,
    obtener_config_ia,
)

analisis_datos_bp = Blueprint("analisis_datos", __name__)
logger = logging.getLogger(__name__)

# Vercel corta la función a los 60 s: la IA recibe lo que queda hasta ~50 s, y como mínimo 10 s.
LIMITE_SEGUNDOS = 50
TIMEOUT_MINIMO_IA = 10
# Igual que la Auditoría de chats (tools/auditoria_chats.py: RAZONAMIENTO_DEFECTO).
RAZONAMIENTO_DEFECTO = "low"
SISTEMA_ANALISTA = "Eres un analista de datos senior. Respondes en español, con cifras exactas y sin inventar."


def _config_ia():
    """La misma conexión que la Auditoría de chats (AUDITORIA_CHATS_AI_*): proveedor, clave, modelo,
    modelo de respaldo y razonamiento. Solo se reutiliza la conexión, no el manual ni sus criterios."""
    return obtener_config_ia(razonamiento_defecto=RAZONAMIENTO_DEFECTO)


def estado_ia():
    config = _config_ia()
    if not config["activa"]:
        return {"label": "IA sin configurar", "is_ready": False}
    return {"label": f"IA conectada · {config['model']}", "is_ready": True}


def _mensaje_limite(exc):
    if isinstance(exc, IATemporalError):
        return "El proveedor de IA no respondió a tiempo o está saturado. Intenta de nuevo en unos minutos."
    if exc.diario:
        return "Límite diario de la IA alcanzado (es el mismo cupo que la Auditoría de chats). Intenta mañana."
    return "Límite por minuto de la IA alcanzado. Intenta de nuevo en un minuto."


def generar_analisis_ia(prompt, segundos_usados=0):
    """Pide el análisis en JSON. Si el modelo principal está saturado o sin cupo se prueba el de
    respaldo, siempre que quede tiempo antes del corte de Vercel. Lanza ValueError con un mensaje
    para mostrar en la página."""
    config = _config_ia()
    if not config["activa"]:
        raise ValueError(
            "IA sin configurar: define AUDITORIA_CHATS_AI_API_KEY (la misma IA de la Auditoría de chats) "
            "para obtener el análisis. Abajo tienes el perfil calculado."
        )
    mensajes = [
        {"role": "system", "content": SISTEMA_ANALISTA},
        {"role": "user", "content": prompt},
    ]
    modelos = [config["model"]]
    if config.get("model_respaldo") and config["model_respaldo"] != config["model"]:
        modelos.append(config["model_respaldo"])

    inicio = time.monotonic()
    for indice, modelo in enumerate(modelos):
        restante = LIMITE_SEGUNDOS - segundos_usados - (time.monotonic() - inicio)
        try:
            return completar_json(mensajes, dict(config, model=modelo), timeout=max(TIMEOUT_MINIMO_IA, int(restante)))
        except IARateLimitError as exc:
            queda_tiempo = LIMITE_SEGUNDOS - segundos_usados - (time.monotonic() - inicio) >= TIMEOUT_MINIMO_IA
            if indice + 1 < len(modelos) and queda_tiempo:
                logger.warning("Modelo %s sin cupo o saturado; se prueba el de respaldo", modelo)
                continue
            raise ValueError(_mensaje_limite(exc)) from exc
        except (IAConfigError, IARespuestaError) as exc:
            raise ValueError(str(exc)) from exc
    raise ValueError("La IA no pudo hacer el análisis.")


@analisis_datos_bp.route("/analisis-datos", methods=["GET", "POST"])
def index():
    contexto = {
        "pregunta": "",
        "contexto_usuario": "",
        "avisos": [],
        "advertencia": "",
        "analisis": None,
        "perfiles": [],
        "markdown": "",
        "datos_informe": "",
        "procesado": False,
    }

    if request.method == "POST":
        inicio = time.monotonic()
        contexto["pregunta"] = limpiar_texto(request.form.get("pregunta"))
        contexto["contexto_usuario"] = limpiar_texto(request.form.get("contexto"))
        try:
            lectura = leer_archivos(request.files.getlist("archivos"))
            contexto["avisos"] = lectura["avisos"]
            perfiles = [perfilar_tabla(t["nombre"], t["df"]) for t in lectura["tablas"]]
            muestras = {t["nombre"]: muestra_texto(t["df"]) for t in lectura["tablas"]}
            contexto["perfiles"] = perfiles
            contexto["procesado"] = True

            if perfiles or lectura["textos"]:
                prompt = construir_prompt(
                    perfiles,
                    muestras,
                    lectura["textos"],
                    contexto["pregunta"],
                    contexto["contexto_usuario"],
                    avisos=contexto["avisos"],
                )
                try:
                    analisis = parsear_analisis(
                        generar_analisis_ia(prompt, segundos_usados=time.monotonic() - inicio)
                    )
                    if any(analisis.values()):
                        contexto["analisis"] = analisis
                    else:
                        contexto["advertencia"] = (
                            "La IA respondió sin contenido. Vuelve a intentarlo; abajo tienes el perfil calculado."
                        )
                except Exception as exc:
                    logger.exception("Error pidiendo el análisis a la IA")
                    contexto["advertencia"] = mensaje_error_publico(exc, "La IA no pudo hacer el análisis")
            else:
                contexto["advertencia"] = "No se pudo leer ningún archivo. Revisa los avisos."
            contexto["markdown"] = analisis_a_markdown(contexto["analisis"], perfiles)
            if contexto["analisis"]:
                archivos = [t["nombre"].split(" · ")[0] for t in lectura["tablas"]] + [
                    t["nombre"] for t in lectura["textos"]
                ]
                contexto["datos_informe"] = datos_informe(
                    contexto["analisis"],
                    perfiles,
                    list(dict.fromkeys(archivos)),
                    contexto["pregunta"],
                    contexto["contexto_usuario"],
                )
        except Exception as exc:
            logger.exception("Error en Análisis de datos")
            contexto["advertencia"] = mensaje_error_publico(exc, "No se pudo analizar")

    return render_template(
        "analisis_datos.html",
        secciones=SECCIONES,
        max_archivos=MAX_ARCHIVOS,
        max_bytes=MAX_TOTAL_BYTES,
        estado_ia=estado_ia(),
        **contexto,
    )


# --- Informe ejecutivo (imprimible a PDF) ---------------------------------------------------
# El análisis no se guarda: la página de resultados envía este JSON por POST y el informe lo
# muestra. Como el contenido llega del navegador, se valida y se sanea antes de mostrarlo.
MAX_INFORME_BYTES = 2 * 1024 * 1024
CLAVES_COLUMNA = ("nombre", "tipo", "vacios", "vacios_pct", "unicos", "min", "max", "promedio", "mediana", "suma")
ERROR_INFORME = "El informe no tiene un análisis válido. Vuelve a la herramienta y genera el análisis de nuevo."


def datos_informe(analisis, perfiles, archivos, pregunta, contexto):
    return json.dumps(
        {"analisis": analisis, "perfiles": perfiles, "archivos": archivos, "pregunta": pregunta, "contexto": contexto},
        ensure_ascii=False,
    )


def _entero(valor):
    try:
        return max(int(valor), 0)
    except (TypeError, ValueError):
        return 0


def _texto(valor, limite=500):
    return str(valor if valor is not None else "")[:limite]


def _sanear_perfil(perfil):
    if not isinstance(perfil, dict):
        return None
    detalle = []
    for col in perfil.get("detalle") or []:
        if isinstance(col, dict):
            detalle.append({clave: col.get(clave) for clave in CLAVES_COLUMNA})
    return {
        "nombre": _texto(perfil.get("nombre")) or "Tabla",
        "filas": _entero(perfil.get("filas")),
        "columnas": _entero(perfil.get("columnas")),
        "duplicados": _entero(perfil.get("duplicados")),
        "detalle": detalle,
    }


def leer_datos_informe(texto):
    """Valida el JSON enviado desde la página de resultados. Lanza ValueError si no sirve."""
    if not texto or len(texto) > MAX_INFORME_BYTES:
        raise ValueError(ERROR_INFORME)
    try:
        datos = json.loads(texto)
    except ValueError as exc:
        raise ValueError(ERROR_INFORME) from exc
    if not isinstance(datos, dict) or not isinstance(datos.get("analisis"), dict):
        raise ValueError(ERROR_INFORME)
    texto_libre = datos["analisis"].get("texto_libre")
    if isinstance(texto_libre, str) and texto_libre.strip():
        analisis = {"texto_libre": texto_libre.strip()[:50000]}
    else:
        analisis = parsear_analisis(datos["analisis"])
    if not any(analisis.values()):
        raise ValueError(ERROR_INFORME)
    perfiles = [p for p in map(_sanear_perfil, datos.get("perfiles") or []) if p]
    archivos = [_texto(a, 200) for a in (datos.get("archivos") or []) if isinstance(a, str)]
    return {
        "analisis": analisis,
        "perfiles": perfiles,
        "archivos": archivos,
        "pregunta": _texto(datos.get("pregunta"), 2000),
        "contexto": _texto(datos.get("contexto"), 500),
    }


def _kpis_informe(datos):
    perfiles = datos["perfiles"]
    celdas = sum(p["filas"] * p["columnas"] for p in perfiles)
    vacias = sum(_entero(c.get("vacios")) for p in perfiles for c in p["detalle"])
    kpis = [
        ("Archivos", len(datos["archivos"])),
        ("Tablas", len(perfiles)),
        ("Filas", sum(p["filas"] for p in perfiles)),
        ("Filas duplicadas", sum(p["duplicados"] for p in perfiles)),
    ]
    if celdas:
        kpis.append(("Celdas vacías", f"{vacias * 100 / celdas:.1f}%"))
    return kpis


@analisis_datos_bp.route("/analisis-datos/informe", methods=["GET", "POST"])
def informe():
    if request.method == "GET":
        return redirect(url_for("analisis_datos.index"))
    try:
        datos = leer_datos_informe(request.form.get("datos", ""))
    except ValueError as exc:
        return render_template("analisis_datos_informe.html", error=str(exc)), 400

    from tools.auditoria_chats import _logo_informe

    analisis = datos["analisis"]
    conclusion = analisis.get("conclusion_ejecutiva") or analisis.get("resumen") or ""
    return render_template(
        "analisis_datos_informe.html",
        error="",
        datos=datos,
        analisis=analisis,
        conclusion=conclusion,
        kpis=_kpis_informe(datos),
        generado=datetime.now(ZoneInfo(_timezone())).strftime("%d/%m/%Y %H:%M"),
        logo=_logo_informe(),
    )
