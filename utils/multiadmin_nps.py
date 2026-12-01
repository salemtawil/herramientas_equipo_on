"""Cliente de solo lectura del NPS de cada sistema en Multiadmin (admin.compi.sh).

Cada sistema expone GET /projects/<clave>/nps?startDate=<ms>&endDate=<ms>. Complice (veho) no
acepta fechas: siempre devuelve todo y se filtra aquí. Nunca se escribe nada en Multiadmin.
"""

from concurrent.futures import ThreadPoolExecutor

import requests

from utils.multiadmin_llamadas import _base_url, _headers, _token

# (clave de API, nombre visible), en el orden del multiadmin.
SISTEMAS = [
    ("compinche", "Compinche"),
    ("paripe", "Paripe"),
    ("ready4drive", "Ready4Drive"),
    ("veho", "Complice"),
    ("shipt", "Camarada"),
    ("zifty", "Secuaz"),
    ("chispita", "Chispita"),
    ("thunder", "OffersFlow"),
]
NOMBRES = dict(SISTEMAS)
SIN_FILTRO_DE_FECHAS = {"veho"}
TIMEOUT = 20


class MultiadminNpsError(Exception):
    pass


def _texto(valor):
    return valor.strip() if isinstance(valor, str) else ""


def _numero(valor):
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    if isinstance(valor, str) and valor.strip():
        try:
            return float(valor)
        except ValueError:
            return None
    return None


def _a_ms(valor):
    numero = _numero(valor)
    if numero is None or numero <= 0:
        return None
    return int(numero * 1000 if numero < 1e12 else numero)


def normalizar(item):
    """Respuesta de NPS con las mismas reglas que el multiadmin."""
    telefono = _texto(item.get("phoneNumber"))
    # Compinche, Paripe y OffersFlow mandan `timestamp`; el resto, `createdAt`.
    creado = item.get("timestamp") if item.get("timestamp") not in (None, "") else item.get("createdAt")
    creado_txt = str(creado) if creado not in (None, "") else ""
    return {
        "id": _texto(item.get("id")) or _texto(item.get("npsId")) or f"{telefono}-{creado_txt}",
        "telefono": telefono,
        "nombre": _texto(item.get("name")),
        "puntaje": _numero(item.get("score")),
        "comentario": _texto(item.get("comment")),
        # Compinche y OffersFlow traen la región del usuario (sirve para la zona horaria al llamar).
        "region": _texto(item.get("region")) or _texto(item.get("humanRegion")),
        "creado_ms": _a_ms(creado),
    }


def _extraer_lista(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for clave in ("items", "Items", "data"):
            if isinstance(data.get(clave), list):
                return data[clave]
    return []


def _get(ruta, params, sesion):
    url = _base_url() + ruta
    try:
        respuesta = sesion.get(url, headers=_headers(_token()), params=params, timeout=TIMEOUT)
        if respuesta.status_code in (401, 403):
            respuesta = sesion.get(url, headers=_headers(_token(forzar=True)), params=params, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise MultiadminNpsError(f"No se pudo conectar con Multiadmin: {type(exc).__name__}.") from exc
    except RuntimeError as exc:  # sin tokens configurados
        raise MultiadminNpsError(f"No se pudo obtener el acceso a Multiadmin: {exc}") from exc
    if not respuesta.ok:
        raise MultiadminNpsError(f"Multiadmin respondió {respuesta.status_code} al pedir el NPS.")
    try:
        return respuesta.json()
    except ValueError as exc:
        raise MultiadminNpsError("Multiadmin devolvió una respuesta que no es JSON.") from exc


def listar_nps(clave, desde_ms, hasta_ms, sesion=None):
    """Respuestas de NPS de un sistema entre dos instantes (ms epoch), normalizadas."""
    sesion = sesion or requests
    params = None if clave in SIN_FILTRO_DE_FECHAS else {"startDate": int(desde_ms), "endDate": int(hasta_ms)}
    respuestas = [normalizar(i) for i in _extraer_lista(_get(f"/projects/{clave}/nps", params, sesion)) if isinstance(i, dict)]
    if params is None:
        respuestas = [r for r in respuestas if r["creado_ms"] is not None and desde_ms <= r["creado_ms"] <= hasta_ms]
    return respuestas


def listar_todos(desde_ms, hasta_ms, claves=None):
    """NPS de los sistemas pedidos (por defecto, los 8) en paralelo; el error de uno no afecta a los demás."""
    claves = [c for c, _ in SISTEMAS if claves is None or c in claves]

    def uno(clave):
        try:
            return clave, {"respuestas": listar_nps(clave, desde_ms, hasta_ms), "error": ""}
        except MultiadminNpsError as exc:
            return clave, {"respuestas": [], "error": str(exc)}

    if not claves:
        return {}
    with ThreadPoolExecutor(max_workers=len(claves)) as pool:
        return dict(pool.map(uno, claves))
