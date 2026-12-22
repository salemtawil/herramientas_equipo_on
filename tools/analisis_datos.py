import logging
import time

from flask import Blueprint, render_template, request

from tools.informe_semanal_cs import (
    generate_weekly_report_gemini,
    generate_weekly_report_ollama,
    generate_weekly_report_openai,
    limpiar_texto,
    obtener_estado_ia,
    obtener_ia_config,
)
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
from utils.errores import mensaje_error_publico

analisis_datos_bp = Blueprint("analisis_datos", __name__)
logger = logging.getLogger(__name__)

# Vercel corta la función a los 60 s: la IA recibe lo que queda hasta ~50 s, y como mínimo 10 s.
LIMITE_SEGUNDOS = 50
TIMEOUT_MINIMO_IA = 10
SISTEMA_ANALISTA = "Eres un analista de datos senior. Respondes en español, con cifras exactas y sin inventar."
GENERADORES = {
    "openai": generate_weekly_report_openai,
    "gemini": generate_weekly_report_gemini,
    "ollama": generate_weekly_report_ollama,
}


def generar_texto_ia(prompt, segundos_usados=0):
    """Usa el mismo proveedor que el Informe semanal (WEEKLY_REPORT_AI_PROVIDER), con un timeout
    que deja terminar la página antes del corte de Vercel aunque la IA no responda."""
    config = obtener_ia_config()
    generador = GENERADORES.get(config["provider"])
    if not generador:
        raise ValueError(
            "IA sin configurar: define GEMINI_API_KEY (u OPENAI_API_KEY) para obtener el análisis. "
            "Abajo tienes el perfil calculado."
        )
    timeout = max(TIMEOUT_MINIMO_IA, LIMITE_SEGUNDOS - int(segundos_usados))
    try:
        return generador(prompt, config, sistema=SISTEMA_ANALISTA, timeout=timeout)
    except ValueError as exc:
        # Los mensajes vienen de las funciones del Informe semanal, que hablan de «el informe».
        raise ValueError(str(exc).replace("el informe", "el análisis")) from exc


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
                        generar_texto_ia(prompt, segundos_usados=time.monotonic() - inicio)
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
        except Exception as exc:
            logger.exception("Error en Análisis de datos")
            contexto["advertencia"] = mensaje_error_publico(exc, "No se pudo analizar")

    return render_template(
        "analisis_datos.html",
        secciones=SECCIONES,
        max_archivos=MAX_ARCHIVOS,
        max_bytes=MAX_TOTAL_BYTES,
        estado_ia=obtener_estado_ia(),
        **contexto,
    )
