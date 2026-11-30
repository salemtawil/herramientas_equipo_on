"""Llamada a Gemini que devuelve JSON, para el informe ejecutivo de NPS.

Usa la misma configuración que el Informe Semanal CS: GEMINI_API_KEY y GEMINI_WEEKLY_REPORT_MODEL.
"""

import json
import os

import requests

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MODELO_DEFECTO = "gemini-2.5-flash"
TIMEOUT = 40


class GeminiError(Exception):
    pass


def config():
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    return {
        "api_key": api_key,
        "model": (os.getenv("GEMINI_WEEKLY_REPORT_MODEL") or "").strip() or MODELO_DEFECTO,
        "activa": bool(api_key),
    }


def _texto_respuesta(data):
    partes = []
    for candidato in (data or {}).get("candidates") or []:
        for parte in ((candidato or {}).get("content") or {}).get("parts") or []:
            if isinstance(parte, dict) and isinstance(parte.get("text"), str):
                partes.append(parte["text"])
        if partes:
            break
    return "".join(partes).strip()


def _parsear(texto):
    texto = texto.strip()
    if texto.startswith("```"):
        texto = texto.strip("`")
        texto = texto[texto.find("{"):] if "{" in texto else texto
    try:
        data = json.loads(texto)
    except ValueError as exc:
        raise GeminiError("Gemini devolvió una respuesta que no es JSON válido. Intenta generar de nuevo.") from exc
    if not isinstance(data, dict):
        raise GeminiError("Gemini devolvió un JSON con un formato inesperado. Intenta generar de nuevo.")
    return data


def generar_json(prompt, sistema, sesion=None):
    """Devuelve (dict, modelo) o lanza GeminiError con un mensaje legible."""
    cfg = config()
    if not cfg["activa"]:
        raise GeminiError("Configura GEMINI_API_KEY para generar el informe con IA.")
    sesion = sesion or requests
    try:
        respuesta = sesion.post(
            URL.format(model=cfg["model"]),
            headers={"x-goog-api-key": cfg["api_key"], "Content-Type": "application/json"},
            json={
                "systemInstruction": {"parts": [{"text": sistema}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3},
            },
            timeout=TIMEOUT,
        )
    except requests.Timeout as exc:
        raise GeminiError("Gemini tardó demasiado en responder. Intenta de nuevo o usa un periodo más corto.") from exc
    except requests.RequestException as exc:
        raise GeminiError(f"No se pudo conectar con Gemini: {type(exc).__name__}.") from exc
    if respuesta.status_code in (400, 401, 403):
        raise GeminiError("Gemini rechazó la solicitud. Revisa GEMINI_API_KEY, el modelo y los permisos del proyecto.")
    if respuesta.status_code == 429:
        raise GeminiError("Gemini respondió límite de uso o cuota insuficiente. Intenta más tarde.")
    if respuesta.status_code >= 500:
        raise GeminiError("Gemini tuvo un error temporal. Intenta de nuevo en unos minutos.")
    if not respuesta.ok:
        raise GeminiError(f"Gemini respondió {respuesta.status_code}.")
    try:
        texto = _texto_respuesta(respuesta.json())
    except ValueError as exc:
        raise GeminiError("Gemini devolvió una respuesta que no es JSON.") from exc
    if not texto:
        raise GeminiError("Gemini no devolvió contenido para el informe. Intenta de nuevo.")
    return _parsear(texto), cfg["model"]
