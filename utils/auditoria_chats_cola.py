"""Cola de ejecución de la auditoría de chats.

Los lotes marcados «en cola» se procesan solos, de uno en uno y en orden de creación. Un disparador
externo (pg_cron de Supabase) llama cada minuto a la ruta de la cola; cada llamada avanza unos pasos
sin pasar el límite de 60 s de Vercel. Si la IA agota su cupo diario, la cola espera al reinicio del
cupo (medianoche del Pacífico en Gemini) sin gastar llamadas.
"""

import time
from datetime import datetime, time as hora, timedelta, timezone
from zoneinfo import ZoneInfo

ZONA_REINICIO = ZoneInfo("America/Los_Angeles")
MARGEN_REINICIO = timedelta(minutes=5)
# Cada llamada del disparador trabaja casi todo su minuto. Vercel corta a los 60 s: todo debe terminar antes de
# SEGUNDOS_MAXIMOS (la IA recibe solo el tiempo que queda) y pasados SEGUNDOS_PARA_NUEVO_PASO no se empieza otro.
SEGUNDOS_MAXIMOS = 52
SEGUNDOS_PARA_NUEVO_PASO = 35
# IA saturada o límite por minuto: se espera y se reintenta en el mismo minuto, en vez de perder el resto.
ESPERA_REINTENTO = 8
MAX_REINTENTOS = 2
MAX_ERROR = 300


def _reinicio_del_dia(dia):
    return datetime.combine(dia, hora(0, 0), ZONA_REINICIO) + MARGEN_REINICIO


def ultimo_reinicio(ahora):
    """Último reinicio del cupo diario de la IA anterior o igual a `ahora` (en UTC)."""
    local = ahora.astimezone(ZONA_REINICIO)
    reinicio = _reinicio_del_dia(local.date())
    if local < reinicio:
        reinicio = _reinicio_del_dia(local.date() - timedelta(days=1))
    return reinicio.astimezone(timezone.utc)


def proximo_reinicio(ahora):
    local = ultimo_reinicio(ahora).astimezone(ZONA_REINICIO)
    return _reinicio_del_dia(local.date() + timedelta(days=1)).astimezone(timezone.utc)


def _fecha(valor):
    try:
        fecha = datetime.fromisoformat(str(valor))
    except ValueError:
        return None
    return fecha if fecha.tzinfo else fecha.replace(tzinfo=timezone.utc)


def esperando_reinicio(lote, ahora):
    """El lote llegó al límite diario después del último reinicio: todavía no hay cupo."""
    if lote.get("estado") != "limite_diario":
        return False
    fecha = _fecha(lote.get("updated_at"))
    return fecha is None or fecha >= ultimo_reinicio(ahora)


def estado_cola(store, ahora=None):
    ahora = ahora or datetime.now(timezone.utc)
    lotes = store.lotes_en_cola()
    reanuda = proximo_reinicio(ahora) if lotes and esperando_reinicio(lotes[0], ahora) else None
    return {"lotes": lotes, "reanuda": reanuda}


def _ahora_utc():
    return datetime.now(timezone.utc)


def procesar_cola(store, ejecutar, ahora=_ahora_utc, reloj=time.monotonic, dormir=time.sleep):
    """Avanza el primer lote de la cola; al terminarlo sigue con el siguiente mientras haya tiempo.

    `ejecutar(lote_id)` hace un paso y devuelve la respuesta de `motor.ejecutar_paso`.
    """
    inicio = anterior = reloj()
    pasos = reintentos = paso_mas_lento = 0

    def cabe_otro_paso(transcurrido):
        return transcurrido < SEGUNDOS_PARA_NUEVO_PASO and transcurrido + paso_mas_lento < SEGUNDOS_MAXIMOS

    while True:
        lotes = store.lotes_en_cola()
        if not lotes:
            return {"estado": "vacia", "pasos": pasos}
        lote = lotes[0]
        base = {"lote_id": lote["id"], "pasos": pasos}
        momento = ahora()
        if esperando_reinicio(lote, momento):
            return dict(base, estado="esperando_reinicio", reanuda=proximo_reinicio(momento).isoformat())
        if pasos:
            instante = reloj()
            paso_mas_lento, anterior = max(paso_mas_lento, instante - anterior), instante
            if not cabe_otro_paso(instante - inicio):
                return dict(base, estado="continua")

        try:
            respuesta = ejecutar(lote["id"]) or {}
        except Exception as exc:  # noqa: BLE001 - la cola no debe caerse por un lote
            store.actualizar_lote(lote["id"], {"cola_error": f"{exc.__class__.__name__}: {exc}"[:MAX_ERROR]})
            return dict(base, estado="error", pasos=pasos + 1)
        pasos += 1
        base["pasos"] = pasos
        accion = respuesta.get("accion")

        if accion == "fin":
            store.actualizar_lote(lote["id"], {"en_cola": False, "cola_error": None})
            continue
        if accion in ("error", "configuracion"):
            mensaje = str(respuesta.get("mensaje") or accion)[:MAX_ERROR]
            store.actualizar_lote(lote["id"], {"cola_error": mensaje})
            return dict(base, estado="error", mensaje=mensaje)
        if lote.get("cola_error"):
            store.actualizar_lote(lote["id"], {"cola_error": None})
        if respuesta.get("estado") == "limite_diario":
            return dict(base, estado="esperando_reinicio", reanuda=proximo_reinicio(ahora()).isoformat())
        if int(respuesta.get("esperar_segundos") or 0) > 0:
            if reintentos < MAX_REINTENTOS and cabe_otro_paso(reloj() - inicio + ESPERA_REINTENTO):
                reintentos += 1
                dormir(ESPERA_REINTENTO)
                anterior = reloj()
                continue
            return dict(base, estado="espera", mensaje=respuesta.get("mensaje", ""))
