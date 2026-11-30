"""IA del informe ejecutivo de NPS: la misma conexión que las auditorías (AUDITORIA_CHATS_AI_*).

Solo se reutiliza la conexión (proveedor, clave, modelo y modelo de respaldo). Las instrucciones son
únicamente las del informe de NPS: su criterio versionado y el prompt de utils/nps_informe.py. No se
envían el manual ni los criterios de la auditoría de chats.
"""

import time

from utils.ia_chat import IAConfigError, IARateLimitError, IARespuestaError, completar_json, obtener_config_ia

TIMEOUT = 40
# Solo se prueba el modelo de respaldo si queda tiempo dentro del límite de 60 s de Vercel.
MARGEN_RESPALDO = 20


class IAError(Exception):
    pass


def config():
    return obtener_config_ia()


def _llamar(mensajes, cfg, modelo):
    return completar_json(mensajes, dict(cfg, model=modelo), timeout=TIMEOUT)


def generar_json(prompt, sistema):
    """Devuelve (dict, modelo usado) o lanza IAError con un mensaje legible."""
    cfg = config()
    if not cfg["activa"]:
        raise IAError("Configura AUDITORIA_CHATS_AI_API_KEY (la misma IA de las auditorías) para generar el informe.")
    mensajes = [{"role": "system", "content": sistema}, {"role": "user", "content": prompt}]
    inicio = time.monotonic()
    try:
        return _llamar(mensajes, cfg, cfg["model"]), cfg["model"]
    except IARateLimitError as exc:
        respaldo = cfg.get("model_respaldo")
        if not respaldo or respaldo == cfg["model"] or time.monotonic() - inicio > MARGEN_RESPALDO:
            raise IAError(f"{exc} Intenta generar el informe más tarde.") from exc
        try:
            return _llamar(mensajes, cfg, respaldo), respaldo
        except (IAConfigError, IARateLimitError, IARespuestaError) as exc_respaldo:
            raise IAError(f"{exc_respaldo} Intenta generar el informe más tarde.") from exc_respaldo
    except (IAConfigError, IARespuestaError) as exc:
        raise IAError(str(exc)) from exc
