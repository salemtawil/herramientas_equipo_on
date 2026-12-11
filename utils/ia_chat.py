"""Conector mínimo para APIs de chat compatibles con OpenAI (Groq, OpenRouter, Ollama, Gemini, OpenAI)."""

import json
import os
import re

import requests

BASE_URL_DEFAULT = "https://api.groq.com/openai/v1"
MODEL_DEFAULT = "openai/gpt-oss-120b"
ESPERA_DEFAULT = 20
ESPERA_TEMPORAL = 30


class IAConfigError(Exception):
    pass


class IARespuestaError(Exception):
    pass


class IARateLimitError(Exception):
    def __init__(self, mensaje, esperar_segundos=ESPERA_DEFAULT, diario=False):
        super().__init__(mensaje)
        self.esperar_segundos = esperar_segundos
        self.diario = diario


class IATemporalError(IARateLimitError):
    """Saturación (5xx) o timeout del proveedor: se espera y se reintenta sin gastar intentos del chat."""

    def __init__(self, mensaje, esperar_segundos=ESPERA_TEMPORAL):
        super().__init__(mensaje, esperar_segundos=esperar_segundos, diario=False)


def _env(nombre):
    return str(os.getenv(nombre) or "").strip()


def _limpiar_modelo(valor):
    """Quita comillas, espacios y el prefijo «models/» que suelen colarse al copiar el nombre."""
    modelo = str(valor or "").strip().strip("\"'").strip()
    if modelo.startswith("models/"):
        modelo = modelo[len("models/"):]
    return modelo


def obtener_config_ia(razonamiento_defecto=""):
    """Configuración de la IA. razonamiento_defecto se usa si AUDITORIA_CHATS_AI_RAZONAMIENTO está vacía;
    «auto» en la variable no envía nada y deja decidir al proveedor."""
    api_key = _env("AUDITORIA_CHATS_AI_API_KEY")
    razonamiento = _env("AUDITORIA_CHATS_AI_RAZONAMIENTO").lower()
    por_defecto = not razonamiento and bool(razonamiento_defecto)
    if por_defecto:
        razonamiento = razonamiento_defecto
    if razonamiento == "auto":
        razonamiento = ""
    return {
        "base_url": (_env("AUDITORIA_CHATS_AI_BASE_URL") or BASE_URL_DEFAULT).rstrip("/"),
        "model": _limpiar_modelo(_env("AUDITORIA_CHATS_AI_MODEL")) or MODEL_DEFAULT,
        # Se usa cuando el principal está saturado, tarda demasiado o agotó su cupo (cada modelo tiene el suyo).
        "model_respaldo": _limpiar_modelo(_env("AUDITORIA_CHATS_AI_MODEL_RESPALDO")),
        # Esfuerzo de razonamiento ("low", "medium"...); vacío = no se envía y decide el proveedor.
        "razonamiento": razonamiento,
        # Si el modelo no acepta el valor por defecto, se reintenta sin razonamiento en vez de fallar.
        "razonamiento_por_defecto": por_defecto,
        "api_key": api_key,
        "activa": bool(api_key),
    }


def _es_limite_diario(texto):
    texto = str(texto or "").lower()
    # Groq: "tokens per day (TPD)"; Gemini: "GenerateRequestsPerDayPerProjectPerModel".
    return "per day" in texto or "perday" in texto or "tpd" in texto or "rpd" in texto


def _segundos_espera(respuesta):
    try:
        return max(1, int(float(respuesta.headers.get("retry-after", ESPERA_DEFAULT))))
    except (TypeError, ValueError):
        return ESPERA_DEFAULT


def _parsear_contenido(contenido):
    texto = str(contenido or "").strip()
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", texto, flags=re.IGNORECASE).strip()
    try:
        data = json.loads(texto)
    except ValueError as exc:
        raise IARespuestaError("La IA no devolvió un JSON válido.") from exc
    if not isinstance(data, dict):
        raise IARespuestaError("La IA devolvió un JSON que no es un objeto.")
    return data


def _uso_tokens(data):
    """Tokens de la respuesta (formato OpenAI); vacío si el proveedor no los informa."""
    uso = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(uso, dict):
        return {}

    def entero(valor):
        try:
            return int(valor or 0)
        except (TypeError, ValueError):
            return 0

    entrada = entero(uso.get("prompt_tokens"))
    salida = entero(uso.get("completion_tokens"))
    return {
        "entrada": entrada,
        "salida": salida,
        "razonamiento": entero((uso.get("completion_tokens_details") or {}).get("reasoning_tokens")),
        "cache": entero((uso.get("prompt_tokens_details") or {}).get("cached_tokens")),
        "total": entero(uso.get("total_tokens")) or entrada + salida,
    }


def completar_json(mensajes, config, timeout=60, uso=None):
    """Pide un JSON al modelo. Si se pasa el dict uso, se llena con los tokens consumidos."""
    if not config.get("api_key"):
        raise IAConfigError("Configura AUDITORIA_CHATS_AI_API_KEY para usar la auditoría con IA.")

    url = f"{config['base_url'].rstrip('/')}/chat/completions"
    payload = {
        "model": config["model"],
        "messages": mensajes,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
    if config.get("razonamiento"):
        payload["reasoning_effort"] = config["razonamiento"]
    headers = {"Authorization": f"Bearer {config['api_key']}", "Content-Type": "application/json"}

    try:
        respuesta = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
        raise IATemporalError(
            f"El proveedor de IA no respondió a tiempo ({exc.__class__.__name__}); se reintentará en {ESPERA_TEMPORAL} s."
        ) from exc
    except requests.RequestException as exc:
        raise IARespuestaError(f"No se pudo conectar con el proveedor de IA: {exc.__class__.__name__}.") from exc

    if respuesta.status_code in (401, 403):
        raise IAConfigError(
            "El proveedor de IA rechazó la clave. Revisa AUDITORIA_CHATS_AI_API_KEY y AUDITORIA_CHATS_AI_BASE_URL."
        )
    if respuesta.status_code == 404:
        raise IAConfigError(
            f"El proveedor de IA no tiene el modelo «{config['model']}». Cambia AUDITORIA_CHATS_AI_MODEL "
            "por un modelo disponible en tu cuenta y vuelve a desplegar."
        )
    if respuesta.status_code == 429:
        diario = _es_limite_diario(respuesta.text)
        mensaje = (
            "Límite diario de la IA alcanzado; retoma mañana."
            if diario
            else "Límite por minuto de la IA alcanzado; se reintentará en unos segundos."
        )
        raise IARateLimitError(mensaje, esperar_segundos=_segundos_espera(respuesta), diario=diario)
    if respuesta.status_code >= 500:
        raise IATemporalError(
            f"El proveedor de IA está saturado o con fallos ({respuesta.status_code}); "
            f"se reintentará en {ESPERA_TEMPORAL} s."
        )
    if respuesta.status_code == 400:
        detalle = respuesta.text.lower()
        if "model" in detalle and ("name" in detalle or "not found" in detalle or "format" in detalle):
            raise IAConfigError(
                f"El proveedor de IA no acepta el nombre de modelo «{config['model']}». Revisa "
                "AUDITORIA_CHATS_AI_MODEL (y AUDITORIA_CHATS_AI_MODEL_RESPALDO): debe ser el identificador exacto, "
                "por ejemplo gemini-3.8-flash, sin espacios ni comillas."
            )
        if "reasoning" in detalle or "thinking" in detalle:
            if config.get("razonamiento_por_defecto"):
                sin_razonamiento = dict(config, razonamiento="", razonamiento_por_defecto=False)
                return completar_json(mensajes, sin_razonamiento, timeout=timeout, uso=uso)
            raise IAConfigError(
                f"El modelo «{config['model']}» no acepta el razonamiento «{config.get('razonamiento')}». "
                "Borra AUDITORIA_CHATS_AI_RAZONAMIENTO o prueba otro valor."
            )
    if respuesta.status_code >= 400:
        raise IARespuestaError(f"El proveedor de IA respondió {respuesta.status_code}: {respuesta.text[:200]}")

    try:
        data = respuesta.json()
        contenido = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise IARespuestaError("La respuesta del proveedor de IA no tiene el formato esperado.") from exc

    if uso is not None:
        uso.update(_uso_tokens(data))
    return _parsear_contenido(contenido)
