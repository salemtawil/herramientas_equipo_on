"""«Requiere atención» del panel principal: lo pendiente de cada herramienta.

Solo lee; nunca escribe. Cada fuente se consulta por separado y en paralelo: si una falla o tarda
demasiado, su tarjeta queda «Sin datos» y las demás se muestran igual.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout

from werkzeug.datastructures import MultiDict

logger = logging.getLogger(__name__)

# Segundos máximos de espera por el conjunto de fuentes (NPS consulta los 8 sistemas).
ESPERA_MAXIMA = 25

# Tonos: "alerta" (atrasado), "aviso" (hay pendientes), "ok" (al día), "sin_datos".
ESTADOS = {
    "alerta": "Atrasado",
    "aviso": "Pendiente",
    "ok": "Al día",
    "sin_datos": "Sin datos",
}

# Orden de las tarjetas y a qué herramienta lleva cada una cuando no hay datos.
FUENTES = [
    ("nps", "Detractores de NPS por contactar", "nps_sistemas.detractores"),
    ("chats", "Chats marcados para revisar", "auditoria_chats.index"),
    ("csat", "Negativos de CSAT por confirmar", "auditoria_csat.auditoria_csat"),
    ("usuarios", "Sistemas con error en Usuarios activos", "usuarios_activos.index"),
]


def _aviso(clave, valor, detalle, tono, endpoint=None, **params):
    titulo, endpoint_defecto = next((t, e) for c, t, e in FUENTES if c == clave)
    return {
        "clave": clave,
        "titulo": titulo,
        "valor": valor,
        "detalle": detalle,
        "tono": tono,
        "estado": ESTADOS[tono],
        "endpoint": endpoint or endpoint_defecto,
        "params": params,
    }


def sin_datos(clave, detalle="No se pudo consultar. Abre la herramienta para ver el detalle."):
    return _aviso(clave, "—", detalle, "sin_datos")


def tarjetas_cargando():
    """Tarjetas que se muestran mientras llegan los datos (y sin JavaScript)."""
    return [
        dict(sin_datos(clave, "Cargando…"), estado="Cargando")
        for clave, _, _ in FUENTES
    ]


def aviso_nps():
    from tools import nps_sistemas as nps

    filtros = nps._filtros(MultiDict())  # periodo por defecto, el mismo que abre Seguimiento
    filtros.update(estado="todos", semana=None)
    lunes = nps.nps_periodo.lunes_del_rango(filtros["desde"], filtros["hasta"])
    por_sistema = nps.multiadmin_nps.listar_todos(
        *nps.nps_periodo.rango_ms(filtros["desde"], filtros["hasta"]), claves=filtros["sistemas"]
    )
    _, conteo, avisos, error_store = nps._detractores_con_seguimiento(por_sistema, lunes, filtros)
    if error_store or avisos:  # sin el seguimiento guardado, todos parecerían pendientes
        return sin_datos("nps", "No se pudo leer el seguimiento guardado.")
    pendientes, fuera = conteo.get("pendiente", 0), conteo.get("fuera_plazo", 0)
    periodo = nps.nps_periodo.etiqueta(filtros["desde"], filtros["hasta"])
    fallidos = sum(1 for datos in por_sistema.values() if datos.get("error"))
    detalle = f"{fuera} fuera de plazo (más de {nps.PLAZO_HORAS} h) · {periodo}"
    if fallidos:
        detalle += f" · {fallidos} sistema(s) sin responder"
    tono = "alerta" if fuera else ("aviso" if pendientes else "ok")
    return _aviso("nps", pendientes, detalle, tono, estado="fuera_plazo" if fuera else "pendiente")


def aviso_chats():
    from tools.auditoria_chats import ESTADOS_LOTE
    from utils.auditoria_chats_store import obtener_store

    store = obtener_store()
    lotes = store.listar_lotes(limite=1)
    if not lotes:
        return _aviso("chats", 0, "Todavía no hay lotes de auditoría.", "ok")
    lote = lotes[0]
    por_revisar = sum(
        1 for chat in store.listar_estados_chats(lote["id"])
        if chat.get("por_revisar") and chat.get("estado") not in ("revisado", "descartado")
    )
    estado_lote = ESTADOS_LOTE.get(lote.get("estado"), lote.get("estado") or "")
    detalle = f"Último lote: {lote.get('etiqueta') or 'sin nombre'} · {estado_lote}"
    tono = "aviso" if por_revisar or lote.get("estado") == "con_errores" else "ok"
    return _aviso("chats", por_revisar, detalle, tono, endpoint="auditoria_chats.ver_lote", lote_id=lote["id"])


def aviso_csat():
    from tools.auditoria_csat import _fecha_de_periodo
    from utils.auditoria_csat_store import obtener_store_csat
    from utils.csat_periodos import formatear_periodo

    periodos = obtener_store_csat().listar_periodos(limite=1, solo_oficiales=True)
    if not periodos:
        return _aviso("csat", 0, "Todavía no hay auditorías guardadas.", "ok")
    periodo = periodos[0]
    pendientes = int(periodo.get("negativos_pendientes") or 0)
    texto = formatear_periodo(_fecha_de_periodo(periodo["fecha_inicio"]), _fecha_de_periodo(periodo["fecha_fin"]))
    detalle = f"Auditoría del {texto} · CSAT ajustado {periodo.get('csat_ajustado', '—')}%"
    return _aviso("csat", pendientes, detalle, "aviso" if pendientes else "ok", period_id=periodo["id"])


def aviso_usuarios():
    from tools.servicios_usuarios_activos import obtener_estado_actual_con_metadata

    estado = obtener_estado_actual_con_metadata()
    if estado.get("source") == "base" or estado.get("updated_at") in (None, "", "-"):
        return sin_datos("usuarios", "Todavía no hay un muestreo guardado.")
    con_error = [
        str(item.get("system") or "?")
        for item in estado.get("data") or []
        if item.get("error") or str(item.get("progress") or "").lower() == "error"
    ]
    detalle = (", ".join(con_error) if con_error else "Todos respondieron") + f" · actualizado {estado['updated_at']}"
    return _aviso("usuarios", len(con_error), detalle, "alerta" if con_error else "ok")


CONSULTAS = {
    "nps": aviso_nps,
    "chats": aviso_chats,
    "csat": aviso_csat,
    "usuarios": aviso_usuarios,
}


def _consultar(clave):
    try:
        return CONSULTAS[clave]()
    except Exception as exc:  # una fuente caída no rompe el panel
        logger.warning("Panel principal: no se pudo consultar %s: %s", clave, exc)
        return sin_datos(clave)


def avisos_inicio():
    """Una tarjeta por fuente, en el orden de FUENTES."""
    claves = [clave for clave, _, _ in FUENTES]
    executor = ThreadPoolExecutor(max_workers=len(claves))
    futuros = {clave: executor.submit(_consultar, clave) for clave in claves}
    limite = time.monotonic() + ESPERA_MAXIMA
    avisos = []
    for clave in claves:
        try:
            avisos.append(futuros[clave].result(timeout=max(0, limite - time.monotonic())))
        except FuturesTimeout:
            logger.warning("Panel principal: %s tardó más de %s s", clave, ESPERA_MAXIMA)
            avisos.append(sin_datos(clave, "La consulta tardó demasiado. Abre la herramienta para ver el detalle."))
    executor.shutdown(wait=False)
    return avisos
