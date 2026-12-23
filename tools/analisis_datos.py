import json
import logging
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

from tools.informe_semanal_cs import limpiar_texto
from utils.analisis_datos import (
    MAX_ARCHIVOS,
    MAX_FILAS_MUESTRA,
    MAX_TOTAL_BYTES,
    SECCIONES,
    analisis_a_markdown,
    construir_prompt,
    leer_archivos,
    muestra_texto,
    parsear_analisis,
    perfilar_tabla,
    sin_valores,
)
from utils.analisis_notas import IndiceDatos, cifras_sin_respaldo, formato_pct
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
PARTE_MODELO_PRINCIPAL = 0.6
# La segunda pasada por notas sin clasificar solo se hace si después queda tiempo para redactar.
RESERVA_REDACCION = 20
MAX_CLASIFICACION_CHARS = 1_000_000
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
        if indice + 1 < len(modelos):
            # Si el principal se cuelga, que al de respaldo le quede tiempo.
            restante *= PARTE_MODELO_PRINCIPAL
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


def _pedir_clasificacion(indice, prompt, transcurrido, reserva=0):
    """La IA dice el tema de cada nota y, en una segunda pasada si queda tiempo, el de las que dejó fuera.
    `reserva` son los segundos que hay que guardar para redactar en la misma petición."""
    respuesta = generar_analisis_ia(prompt, segundos_usados=transcurrido())
    extra = None
    pendientes = indice.prompt_pendientes(respuesta)
    if pendientes and LIMITE_SEGUNDOS - transcurrido() >= reserva + TIMEOUT_MINIMO_IA:
        try:
            extra = generar_analisis_ia(pendientes, segundos_usados=transcurrido() + reserva)
        except Exception:
            logger.warning("No se pudieron clasificar las notas pendientes; se citan textuales", exc_info=True)
    return {"respuesta": respuesta, "extra": extra}


def _leer_clasificacion(texto):
    """Lo que devolvió /clasificar y reenvía el navegador; {} si no llegó o no sirve."""
    try:
        datos = json.loads(texto) if texto and len(texto) <= MAX_CLASIFICACION_CHARS else {}
    except (ValueError, RecursionError):
        return {}
    if not isinstance(datos, dict):
        return {}
    if isinstance(datos.get("error"), str) and datos["error"].strip():
        return {"error": limpiar_texto(datos["error"])[:300]}
    if not isinstance(datos.get("respuesta"), dict):
        return {}
    extra = datos.get("extra")
    return {"respuesta": datos["respuesta"], "extra": extra if isinstance(extra, dict) else None}


def _clasificar_notas(indice, pregunta, contexto, avisos, transcurrido, clasificacion):
    """Notas contadas por el servidor a partir de la clasificación de la IA. Devuelve None si no hay notas."""
    if not indice.tiene_notas:
        return None
    avisos.extend(indice.avisos)
    # También numera las notas (N1, N2...): los mismos archivos dan los mismos números en los dos pasos.
    prompt = indice.prompt_notas(pregunta, contexto, avisos)
    if clasificacion.get("error"):
        raise ValueError(clasificacion["error"])
    if not clasificacion:  # sin JavaScript todo va en una sola petición
        clasificacion = _pedir_clasificacion(indice, prompt, transcurrido, RESERVA_REDACCION)
    return indice.resolver(clasificacion["respuesta"], clasificacion["extra"])


@analisis_datos_bp.route("/analisis-datos/clasificar", methods=["POST"])
def clasificar():
    """Primer paso, en su propia petición: así la clasificación no le quita tiempo a la redacción
    (Vercel corta cada petición a los 60 s). Sin notas devuelve {} y no gasta IA."""
    inicio = time.monotonic()
    try:
        lectura = leer_archivos(request.files.getlist("archivos"))
        perfiles = [perfilar_tabla(t["nombre"], t["df"]) for t in lectura["tablas"]]
        indice = IndiceDatos(lectura["tablas"], perfiles)
        if not indice.tiene_notas or not _config_ia()["activa"]:
            return jsonify({})
        prompt = indice.prompt_notas(limpiar_texto(request.form.get("pregunta")), limpiar_texto(request.form.get("contexto")))
        return jsonify(_pedir_clasificacion(indice, prompt, lambda: time.monotonic() - inicio))
    except Exception as exc:
        logger.exception("Error clasificando las notas")
        return jsonify({"error": mensaje_error_publico(exc, "La IA no pudo clasificar las notas")})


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
        "nombre_md": "",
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
            indice = IndiceDatos(lectura["tablas"], perfiles)
            # Con notas no van filas sueltas: la IA redacta con los totales ya contados.
            muestras = {} if indice.tiene_notas else {
                t["nombre"]: muestra_texto(t["df"], MAX_FILAS_MUESTRA) for t in lectura["tablas"]
            }
            contexto["perfiles"] = perfiles
            contexto["procesado"] = True

            if perfiles or lectura["textos"]:
                def transcurrido():
                    return time.monotonic() - inicio

                try:
                    resultado = _clasificar_notas(
                        indice, contexto["pregunta"], contexto["contexto_usuario"], contexto["avisos"], transcurrido,
                        _leer_clasificacion(request.form.get("clasificacion")),
                    )
                    prompt = construir_prompt(
                        perfiles,
                        muestras,
                        lectura["textos"],
                        contexto["pregunta"],
                        contexto["contexto_usuario"],
                        avisos=contexto["avisos"],
                        indice=indice,
                        resultado=resultado,
                    )
                    try:
                        if resultado and LIMITE_SEGUNDOS - transcurrido() < TIMEOUT_MINIMO_IA:
                            raise ValueError("La clasificación de las notas tardó demasiado.")
                        respuesta = generar_analisis_ia(prompt, segundos_usados=transcurrido())
                    except Exception as exc:
                        if not (resultado and resultado["notas"]):
                            raise
                        logger.warning("Notas clasificadas, pero falló la redacción", exc_info=True)
                        respuesta = {}
                        contexto["advertencia"] = mensaje_error_publico(
                            exc, "La IA clasificó las notas pero no alcanzó a redactar el informe; vuelve a analizar"
                        )
                    analisis = parsear_analisis(respuesta)
                    redactado = any(analisis.values())
                    dudosas = cifras_sin_respaldo(analisis, prompt) if perfiles else []
                    if dudosas:
                        contexto["avisos"].append(
                            "Revisa estas cifras antes de enviar el informe; no salen directamente de los datos: "
                            + " · ".join(f"«{frase[:200]}»" for frase in dudosas[:5])
                        )
                    grupos = resultado["notas"] if resultado else []
                    analisis.update(
                        notas=grupos,
                        alcance_notas=resultado["alcance_notas"] if resultado else "",
                        indicadores=indice.indicadores(respuesta, grupos),
                    )
                    if redactado or grupos:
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
            archivos = [t["nombre"].split(" · ")[0] for t in lectura["tablas"]] + [
                t["nombre"] for t in lectura["textos"]
            ]
            archivos = list(dict.fromkeys(archivos))
            contexto["nombre_md"] = nombre_informe(archivos, _ahora(), "Análisis de datos") + ".md"
            # Sin la redacción el informe para gerencia quedaría a medias.
            if contexto["analisis"] and any(contexto["analisis"].get(clave) for clave, _ in SECCIONES):
                contexto["datos_informe"] = datos_informe(
                    contexto["analisis"],
                    [sin_valores(p, t, personas=True) for p, t in zip(perfiles, indice.tablas)],
                    archivos,
                    contexto["pregunta"],
                    contexto["contexto_usuario"],
                )
        except Exception as exc:
            logger.exception("Error en Análisis de datos")
            contexto["advertencia"] = mensaje_error_publico(exc, "No se pudo analizar")

    return render_template(
        "analisis_datos.html",
        formato_pct=formato_pct,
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
MAX_VALORES_ANEXO = 5
SI_NO = {"true": "Sí", "false": "No"}
ERROR_INFORME = "El informe no tiene un análisis válido. Vuelve a la herramienta y genera el análisis de nuevo."


def datos_informe(analisis, perfiles, archivos, pregunta, contexto):
    return json.dumps(
        {"analisis": analisis, "perfiles": perfiles, "archivos": archivos, "pregunta": pregunta, "contexto": contexto},
        ensure_ascii=False,
    )


def _ahora():
    return datetime.now(ZoneInfo(_timezone()))


def nombre_informe(archivos, ahora, prefijo="Informe ejecutivo"):
    """Nombre único para la descarga: archivo analizado más fecha y hora con segundos, sin los
    caracteres que Windows no admite."""
    base = re.sub(r"\.\w{1,5}$", "", archivos[0]) if archivos else ""
    base = " ".join(re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", base).split())[:70].strip(" .") or "Análisis de datos"
    if len(archivos) > 1:
        base += f" y {len(archivos) - 1} más"
    return f"{prefijo} - {base} - {ahora:%Y-%m-%d %H.%M.%S}"


def _entero(valor):
    try:
        return max(int(valor), 0)
    except (TypeError, ValueError):
        return 0


def _texto(valor, limite=500):
    return str(valor if valor is not None else "")[:limite]


def _dicts(valor):
    return [x for x in valor if isinstance(x, dict)] if isinstance(valor, list) else []


def _porcentaje(valor):
    try:
        return formato_pct(min(max(float(valor), 0), 100))
    except (TypeError, ValueError):
        return formato_pct(0)


def _sanear_columna(col, filas):
    vacios = min(_entero(col.get("vacios")), filas)
    con_dato = filas - vacios
    unicos = _entero(col.get("unicos"))
    # Solo se listan los valores cuando se repiten; en nombres o teléfonos no dicen nada.
    top = col.get("top") if isinstance(col.get("top"), list) and unicos * 2 <= con_dato else []
    valores = [
        f"{SI_NO.get(_texto(par[0]).lower(), _texto(par[0], 60))} ({_entero(par[1])})"
        for par in top[:MAX_VALORES_ANEXO]
        if isinstance(par, list) and len(par) == 2
    ]
    return {
        "nombre": _texto(col.get("nombre"), 200),
        "vacios": vacios,
        "con_dato": con_dato,
        "con_dato_pct": _porcentaje(con_dato * 100 / filas if filas else 0),
        "unicos": unicos,
        "valores": " · ".join(valores),
    }


def _sanear_perfil(perfil):
    """Lo que se muestra en el anexo: sin columnas vacías ni mínimos, máximos o promedios."""
    if not isinstance(perfil, dict):
        return None
    filas = _entero(perfil.get("filas"))
    detalle = [_sanear_columna(c, filas) for c in _dicts(perfil.get("detalle")) if c.get("tipo") != "vacía"]
    return {
        "nombre": _texto(perfil.get("nombre")) or "Tabla",
        "filas": filas,
        "columnas": len(detalle),
        "duplicados": _entero(perfil.get("duplicados")),
        "detalle": detalle,
    }


def _sanear_notas(notas):
    grupos = []
    for grupo in _dicts(notas):
        temas = [
            {
                "tema": _texto(t.get("tema"), 200),
                "detalle": _texto(t.get("detalle"), 1500),
                "cantidad": _entero(t.get("cantidad")),
                "pct": _porcentaje(t.get("pct")),
            }
            for t in _dicts(grupo.get("temas"))
        ]
        if not temas:
            continue
        grupos.append({
            "titulo": _texto(grupo.get("titulo"), 200),
            "criterio": _texto(grupo.get("criterio"), 200),
            "base": _entero(grupo.get("base")),
            "temas": temas,
        })
    return grupos


def _sanear_indicadores(indicadores):
    return [
        (_texto(i.get("etiqueta"), 200), str(_entero(i.get("cantidad"))) + (f" ({_porcentaje(i['pct'])})" if i.get("pct") is not None else ""))
        for i in _dicts(indicadores)
        if i.get("etiqueta")
    ]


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
        "notas": _sanear_notas(datos["analisis"].get("notas")),
        "indicadores": _sanear_indicadores(datos["analisis"].get("indicadores")),
        "alcance_notas": _texto(datos["analisis"].get("alcance_notas"), 1000),
        "perfiles": perfiles,
        "archivos": archivos,
        "pregunta": _texto(datos.get("pregunta"), 2000),
        "contexto": _texto(datos.get("contexto"), 500),
    }


def _kpis_informe(datos):
    perfiles = datos["perfiles"]
    if datos["indicadores"]:
        return [("Total de registros", sum(p["filas"] for p in perfiles))] + datos["indicadores"]
    celdas = sum(p["filas"] * p["columnas"] for p in perfiles)
    vacias = sum(c["vacios"] for p in perfiles for c in p["detalle"])
    kpis = [
        ("Archivos", len(datos["archivos"])),
        ("Tablas", len(perfiles)),
        ("Filas", sum(p["filas"] for p in perfiles)),
        ("Filas duplicadas", sum(p["duplicados"] for p in perfiles)),
    ]
    if celdas:
        kpis.append(("Celdas vacías", _porcentaje(vacias * 100 / celdas)))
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

    ahora = _ahora()
    analisis = datos["analisis"]
    conclusion = analisis.get("conclusion_ejecutiva") or analisis.get("resumen") or ""
    return render_template(
        "analisis_datos_informe.html",
        error="",
        datos=datos,
        analisis=analisis,
        conclusion=conclusion,
        kpis=_kpis_informe(datos),
        generado=ahora.strftime("%d/%m/%Y %H:%M"),
        nombre_archivo=nombre_informe(datos["archivos"], ahora),
        logo=_logo_informe(),
    )
