"""Motor de lotes de la auditoría de chats: un paso por petición."""

import math
import random
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from time import monotonic

from utils.auditoria_chats_pauta import (
    CRITERIOS,
    PAUTA_VERSION,
    construir_mensajes,
    requiere_revision,
    validar_resultado,
)
from utils import multiadmin_llamadas
from utils.auditoria_chats_manual import codigos_para, seleccionar_secciones, version_activa, version_manual
from utils.auditoria_llamadas import (
    cambios_detalle,
    construir_mensajes_resumen_llamadas,
    emparejar,
    validar_resumen_llamadas,
)
from utils.auditoria_llamadas import normalizar_resumen as normalizar_llamada_resumen
from utils.multiadmin_llamadas import MultiadminLlamadasError
from utils.auditoria_chats_rubrica import (
    PAUTA_VERSION_QA,
    construir_mensajes_clasificacion,
    construir_mensajes_evaluacion,
    resultados_criterios,
    validar_clasificacion,
    validar_evaluacion,
)
from utils.auditoria_chats_store import ESTADOS_AUDITADOS, AuditoriaChatsError
from utils import auditoria_incidencias as incidencias_sistema
from utils import auditoria_pauta as pautas
from utils.auditoria_chats_transcripcion import (
    construir_transcripcion,
    construir_transcripcion_v2,
    es_llamada,
    forma_mensajes,
    hay_interaccion,
    ids_mensajes,
    metricas_tiempos,
    periodo_agente,
    tiene_mensajes_de_agente,
)
from utils import auditoria_chats_resumen as resumen_chats
from utils.chatwoot_reportes import _obtener_timezone, _timezone
from utils.ia_chat import IAConfigError, IARateLimitError, IARespuestaError, IATemporalError, completar_json

CHATS_POR_AGENTE_DEFAULT = 10
CHATS_POR_AGENTE_MAX = 20
# «Todos los chats del período»: tope de seguridad de chats por agente (antes de descartar llamadas y chats sin
# interacción) y máximo de agentes por lote. El listado avanza de a PAGINAS_POR_CONTEO páginas por paso.
TOPE_TODOS_LOS_CHATS = 1500
MAX_AGENTES_TODOS_LOS_CHATS = 15
# Muestra al azar que da una nota media con un margen de unos ±10 puntos (95 % de confianza): 96 chats para un
# total muy grande, menos cuando hay pocos (ver muestra_recomendada). Es también el máximo por agente.
MUESTRA_BASE = 96
# Análisis previo de auditables: páginas de Chatwoot por pedido y lecturas de chats en paralelo.
PAGINAS_POR_CONTEO = 15
MAX_CHATS_POR_ANALISIS = 30
HILOS_ANALISIS = 6
MAX_PAGINAS_MUESTREO = 10
# Lotes de chats específicos: tope de chats por lote y cuántos se consultan en Chatwoot por paso.
MAX_CHATS_ESPECIFICOS = 50
CARGAS_POR_PASO = 10
MAX_INTENTOS_IA = 2
# Un paso nunca dura más de 60 s (límite de Vercel): pasado ese margen, el chat «procesando» quedó abandonado.
SEGUNDOS_PROCESANDO_ABANDONADO = 75
# Tiempo total para llamar a la IA en un paso (principal + respaldo), por debajo del límite de Vercel.
PRESUPUESTO_IA_SEGUNDOS = 50
# Con poco tiempo por delante: lo que se le da a un modelo (casi todos los chats tardan menos de 12 s) y el
# mínimo con el que vale la pena llamarlo.
TIMEOUT_IA_CORTO = 15
TIMEOUT_IA_MINIMO = 5
PORCENTAJE_CONTROL = 0.10

ESTADOS_PENDIENTES = ("pendiente", "leido", "clasificado", "procesando")
# El motivo de los chats se pide de a tandas: una llamada clasifica hasta este número de chats leídos.
# Así cada chat usa ~1,1 llamadas en vez de 2 y el cupo diario de la IA rinde casi el doble.
CHATS_POR_CLASIFICACION = 8


PAUTAS_QA = (PAUTA_VERSION_QA, pautas.PAUTA_MANUAL)


def es_lote_qa(lote):
    """Lote con rúbrica por criterios (QA-1.1 o la del manual activo), clasificación previa y llamadas."""
    return (lote or {}).get("pauta_version") in PAUTAS_QA


# ---------------------------------------------------------------------------
# Rango y agentes
# ---------------------------------------------------------------------------


def rango_semana_anterior(hoy, tz_name):
    lunes_actual = hoy - timedelta(days=hoy.weekday())
    lunes_anterior = lunes_actual - timedelta(days=7)
    return lunes_anterior, lunes_anterior + timedelta(days=6)


def _normalizar_nombre(nombre):
    texto = unicodedata.normalize("NFKD", str(nombre or "").strip().lower())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.split())


def resolver_agentes(alcance, detalle, agentes_chatwoot, turnos):
    turno_por_nombre = {}
    for nombre_turno, nombres in (turnos or {}).items():
        for nombre in nombres:
            turno_por_nombre.setdefault(_normalizar_nombre(nombre), nombre_turno)

    candidatos = []
    for agente in agentes_chatwoot or []:
        if agente.get("id") is None:
            continue
        nombre = agente.get("name") or agente.get("available_name") or agente.get("email") or f"Agente {agente['id']}"
        candidatos.append(
            {"id": int(agente["id"]), "nombre": nombre, "turno": turno_por_nombre.get(_normalizar_nombre(nombre))}
        )

    avisos = []
    if alcance == "turno":
        turno = (detalle or {}).get("turno")
        elegidos = [a for a in candidatos if a["turno"] == turno]
        nombres_cruzados = {_normalizar_nombre(a["nombre"]) for a in elegidos}
        avisos = [n for n in (turnos or {}).get(turno, []) if _normalizar_nombre(n) not in nombres_cruzados]
        return elegidos, avisos
    if alcance == "agentes":
        ids = {int(i) for i in (detalle or {}).get("agentes", []) if str(i).strip().isdigit()}
        return [a for a in candidatos if a["id"] in ids], avisos
    return candidatos, avisos


# ---------------------------------------------------------------------------
# Lotes
# ---------------------------------------------------------------------------


def _epoch(dia, hora, tz):
    return int(datetime.combine(dia, hora, tzinfo=tz).timestamp())


def _detalle_pauta(store, detalle, pauta_version):
    """Copia en el detalle del lote la versión del manual (y su rúbrica) que exige la pauta."""
    detalle = dict(detalle or {})
    if pauta_version in PAUTAS_QA:
        version = version_activa(store)
        if not store.indice_manual(version):
            raise AuditoriaChatsError(
                f"El manual de procedimientos (versión {version}) no está cargado. Súbelo y actívalo en el "
                "Panel de auditorías antes de crear lotes."
            )
        detalle["manual_version"] = version
        # Pauta MANUAL: el lote se audita con la rúbrica del manual activo, que se copia en el lote. Sin rúbrica
        # válida no se crea: nunca se cae a QA-1.1 por una extracción fallida. QA-1.1 solo se usa si se pide.
        if pauta_version == pautas.PAUTA_MANUAL:
            rubrica, _ = pautas.rubrica_de_version(store, version)
            problemas = pautas.problemas_rubrica(rubrica)
            if problemas:
                raise AuditoriaChatsError(
                    f"El manual activo (versión {version}) no tiene una rúbrica válida: {'; '.join(problemas)}. "
                    "Sube y activa en el Panel de auditorías un manual con rúbrica para crear lotes."
                )
            detalle["rubrica"] = rubrica
    return detalle


def crear_lote(
    store, *, since, until, alcance, detalle, chats_por_agente, agentes, config_ia, pauta_version=PAUTA_VERSION,
    incluir_llamadas=True, en_cola=False,
):
    tz = _obtener_timezone(_timezone())
    detalle = _detalle_pauta(store, detalle, pauta_version)
    todos_los_chats = chats_por_agente == "todos"
    muestra = chats_por_agente == "muestra"
    if todos_los_chats:
        detalle["todos_los_chats"] = True
        chats_por_agente = TOPE_TODOS_LOS_CHATS
    elif muestra:
        # La cantidad de cada agente se calcula al terminar de listar sus chats del período.
        detalle["muestra_recomendada"] = True
        detalle["periodo_completo"] = True
        chats_por_agente = MUESTRA_BASE
    else:
        try:
            chats_por_agente = int(chats_por_agente)
        except (TypeError, ValueError):
            chats_por_agente = CHATS_POR_AGENTE_DEFAULT
        chats_por_agente = max(1, min(TOPE_TODOS_LOS_CHATS, chats_por_agente))
        if max([chats_por_agente] + [int(a.get("chats") or 0) for a in agentes]) > CHATS_POR_AGENTE_MAX:
            # Más que la muestra rápida: se lista todo el período para elegir al azar entre todos sus chats.
            detalle["periodo_completo"] = True

    descripcion = {"todos": "Todos los agentes", "turno": f"Turno {detalle.get('turno', '')}".strip()}.get(
        alcance, f"{len(agentes)} agentes"
    )
    if todos_los_chats:
        descripcion += " · todos los chats"
    elif muestra:
        descripcion += " · muestra recomendada"
    return store.crear_lote(
        {
            "etiqueta": f"{since:%d/%m} – {until:%d/%m/%Y} · {descripcion}",
            "since": _epoch(since, time(0, 0, 0), tz),
            "until": _epoch(until, time(23, 59, 59), tz),
            "alcance": alcance,
            "alcance_detalle": detalle,
            "chats_por_agente": chats_por_agente,
            "agentes": agentes,
            "agentes_muestreados": [],
            "reservas": {},
            "estado": "muestreando",
            "modelo": config_ia.get("model", ""),
            "pauta_version": pauta_version,
            "en_cola": bool(en_cola),
            **({} if incluir_llamadas or pauta_version not in PAUTAS_QA else {"llamadas_estado": "omitido"}),
        }
    )


def _progreso(chats):
    vigentes = [c for c in chats if c.get("estado") != "descartado"]
    return {
        "total": len(vigentes),
        "auditados": sum(1 for c in vigentes if c.get("estado") in ESTADOS_AUDITADOS),
        "errores": sum(1 for c in vigentes if c.get("estado") == "error"),
        "pendientes": sum(1 for c in vigentes if c.get("estado") in ESTADOS_PENDIENTES),
    }


def _respuesta(store, lote_id, accion, mensaje="", esperar_segundos=0):
    lote = store.obtener_lote(lote_id) or {}
    chats = store.listar_estados_chats(lote_id)
    return {
        "estado": lote.get("estado", ""),
        "accion": accion,
        "mensaje": mensaje,
        "esperar_segundos": int(esperar_segundos),
        "progreso": _progreso(chats),
        "consumo": consumo_ia(chats),
    }


def estado_lote(store, lote_id):
    """Estado, progreso y consumo de IA del lote, sin avanzarlo (para que la página se actualice sola)."""
    respuesta = _respuesta(store, lote_id, "estado")
    return {k: respuesta[k] for k in ("estado", "progreso", "consumo")}


def _recuperar_abandonados(store, chats):
    """`chats` puede venir de listar_estados_chats: la fila completa se lee solo para los abandonados."""
    limite = datetime.now(timezone.utc) - timedelta(seconds=SEGUNDOS_PROCESANDO_ABANDONADO)
    for chat in chats:
        if chat.get("estado") != "procesando":
            continue
        try:
            actualizado = datetime.fromisoformat(str(chat.get("updated_at")))
        except ValueError:
            actualizado = limite
        if actualizado.tzinfo is None:
            actualizado = actualizado.replace(tzinfo=timezone.utc)
        if actualizado <= limite:
            chat = store.obtener_chat(chat["id"]) or chat
            if chat.get("transcripcion_tmp") and (chat.get("detalle") or {}).get("clasificacion"):
                estado = "clasificado"
            else:
                estado = "leido" if chat.get("transcripcion_tmp") else "pendiente"
            store.actualizar_chat(chat["id"], {"estado": estado})


def _fila_chat(lote, agente, conversacion):
    created_at = int(conversacion.get("created_at") or 0)
    return {
        "batch_id": lote["id"],
        "conversation_id": int(conversacion["id"]),
        "agente_id": int(agente["id"]),
        "agente_nombre": agente.get("nombre", ""),
        "turno": agente.get("turno"),
        "conversacion_fecha": datetime.fromtimestamp(created_at, timezone.utc).isoformat() if created_at else None,
        "estado": "pendiente",
        "intentos": 0,
        "por_revisar": False,
        "detalle": {"bandeja_id": conversacion.get("inbox_id")},
    }


def _agente_ya_muestreado(store, lote_id, agente_id):
    actual = store.obtener_lote(lote_id) or {}
    if any(int(m["id"]) == int(agente_id) for m in actual.get("agentes_muestreados") or []):
        return True
    return any(int(c.get("agente_id") or 0) == int(agente_id) for c in store.listar_estados_chats(lote_id))


def _conversaciones_de_agente(chatwoot, agente_id, since, until, bandejas, max_paginas, desde_pagina=1):
    """Conversaciones asignadas al agente en el rango exacto y las bandejas.

    Devuelve también la siguiente página por leer, o None si ya no quedan.
    """
    extra = {"inbox_ids": bandejas} if bandejas else {}

    def en_alcance(conversacion):
        if not since <= int(conversacion.get("created_at") or 0) <= until:
            return False
        bandeja = conversacion.get("inbox_id")
        return not bandejas or bandeja is None or int(bandeja) in bandejas

    conversaciones, siguiente = [], None
    for pagina in range(desde_pagina, desde_pagina + max_paginas):
        resultado = chatwoot.conversaciones_de_agente(agente_id, since, until, page=pagina, **extra)
        if not resultado:
            break
        conversaciones.extend(c for c in resultado if en_alcance(c))
        siguiente = pagina + 1 if pagina == desde_pagina + max_paginas - 1 else None
    return conversaciones, siguiente


def rango_epochs(since, until):
    """Fechas del formulario (date) a epochs del día completo en la zona horaria del equipo."""
    tz = _obtener_timezone(_timezone())
    return _epoch(since, time(0, 0, 0), tz), _epoch(until, time(23, 59, 59), tz)


def contar_chats_de_agente(store, chatwoot, agente_id, since, until, bandejas=None, desde_pagina=1,
                           paginas=PAGINAS_POR_CONTEO):
    """Análisis previo, por tramos de páginas: chats del agente en el período y cuáles faltan por auditar."""
    conversaciones, siguiente = _conversaciones_de_agente(
        chatwoot, agente_id, int(since), int(until), [int(b) for b in bandejas or []], paginas, desde_pagina
    )
    ids = sorted({int(c["id"]) for c in conversaciones if c.get("id") is not None})
    ya_auditados = store.conversaciones_auditadas(ids) if ids else set()
    por_auditar = [i for i in ids if i not in ya_auditados]
    return {
        "chats": len(ids),
        "ya_auditados": len(ids) - len(por_auditar),
        "por_auditar": len(por_auditar),
        "ids": por_auditar,
        "siguiente_pagina": siguiente,
        "incompleto": siguiente is not None,
    }


def motivo_descarte(mensajes, agente_id, agente_nombre, es_qa=True):
    """Regla de los lotes para dejar fuera un chat ya leído: (motivo, texto, periodo del agente)."""
    periodo = periodo_agente(mensajes, agente_id, agente_nombre) if es_qa else None
    if es_llamada(mensajes):
        return "llamada", "es una llamada", periodo
    if not tiene_mensajes_de_agente(mensajes):
        return "sin_respuesta_escrita", "sin respuesta escrita del agente", periodo
    if es_qa and not hay_interaccion(mensajes, periodo):
        # Lo atendió solo el bot, el cliente no volvió a escribir tras el traspaso o no hubo cliente.
        return "sin_interaccion", "no tuvo interacción entre el agente y el cliente", periodo
    return None, "", periodo


def analizar_auditables(chatwoot, agente, ids, hilos=HILOS_ANALISIS):
    """Lee cada chat y aplica las reglas de descarte de los lotes; no guarda nada."""
    def revisar(conversation_id):
        try:
            mensajes = chatwoot.mensajes_de_conversacion(conversation_id)
        except Exception:
            return conversation_id, "no_leido"
        motivo, _, _ = motivo_descarte(mensajes, agente["id"], agente.get("nombre") or "")
        return conversation_id, motivo

    auditables, no_leidos, motivos = [], [], {}
    with ThreadPoolExecutor(max_workers=max(1, hilos)) as ejecutor:
        for conversation_id, motivo in ejecutor.map(revisar, ids):
            if motivo is None:
                auditables.append(conversation_id)
            elif motivo == "no_leido":
                no_leidos.append(conversation_id)
            else:
                motivos[motivo] = motivos.get(motivo, 0) + 1
    return {"auditables": auditables, "motivos": motivos, "no_leidos": no_leidos}


def _marcar_muestreado(store, lote, agente, encontrados, elegidos, cambios=None):
    actual = store.obtener_lote(lote["id"]) or lote
    muestreados = [m for m in actual.get("agentes_muestreados") or [] if int(m["id"]) != int(agente["id"])]
    muestreados.append({"id": agente["id"], "encontrados": encontrados, "elegidos": elegidos})
    cambios = dict(cambios or {}, agentes_muestreados=muestreados)
    if len(muestreados) >= len(lote.get("agentes") or []):
        cambios["estado"] = "auditando"
    store.actualizar_lote(lote["id"], cambios)


def chats_de_agente(lote, agente):
    """Chats a auditar de un agente: su cantidad propia si se eligió una, si no la del lote."""
    return int(agente.get("chats") or lote.get("chats_por_agente") or TOPE_TODOS_LOS_CHATS)


def muestra_recomendada(total):
    """Chats al azar que alcanzan para una nota media fiable de `total` chats (446 → 80, 700 → 85)."""
    return math.ceil(MUESTRA_BASE * total / (MUESTRA_BASE + total - 1)) if total else 0


def auditables_estimados(total, aceptados, descartados):
    """Cuántos de los `total` chats son auditables, según la proporción de los ya leídos.

    El +1 deja lugar a que aparezca alguno mientras quede algo por leer; con todo leído es exacto.
    """
    leidos = aceptados + descartados
    if leidos >= total:
        return aceptados
    return min(total - descartados, math.ceil(total * (aceptados + 1) / (leidos + 1)))


def _completar_muestra(store, lote, chat):
    """Tras leer un chat, agrega de la reserva los que falten para la muestra de su agente.

    La muestra inicial sale de todos sus chats sin auditar; muchos no cuentan, así que se recalcula sobre los
    auditables estimados para no gastar IA de más: 321 chats con ~59 auditables son 37 chats, no 74.
    """
    agente_id = int(chat["agente_id"])
    muestreado = next((m for m in lote.get("agentes_muestreados") or [] if int(m["id"]) == agente_id), None)
    if not muestreado:
        return
    total = int(muestreado.get("encontrados") or 0)
    estados = store.estados_de_agente(lote["id"], agente_id)
    if len(estados) >= total:
        return  # no quedan chats en la reserva
    descartados = estados.count("descartado")
    vigentes = len(estados) - descartados
    aceptados = vigentes - estados.count("pendiente") - estados.count("procesando")
    faltan = muestra_recomendada(auditables_estimados(total, aceptados, descartados)) - vigentes
    if faltan > 0:
        _reponer_desde_reserva(store, lote["id"], chat, faltan)


def _con_muestra_recomendada(lote, agente_id):
    if not (lote.get("alcance_detalle") or {}).get("muestra_recomendada"):
        return False
    return not any(a.get("chats") for a in lote.get("agentes") or [] if int(a["id"]) == int(agente_id))


def _listar_todos_los_chats(store, lote, agente, chatwoot, since, until, bandejas, rng):
    """Lista por tramos de páginas todos los chats sin auditar del agente en el período.

    «Todos los chats»: se agregan todos (hasta el tope). Muestra recomendada: la cantidad sale del total listado,
    salvo que el agente tenga una propia. Con muestra o cantidad específica, al terminar de listar se eligen al azar entre todo el período y el resto queda de reserva para reponer los que se descarten al leerlos
    (llamadas, sin respuesta escrita o sin interacción), así se auditan los que se pidieron.
    """
    actual = store.obtener_lote(lote["id"], con_reservas=True) or lote
    detalle = dict(actual.get("alcance_detalle") or {})
    todos = bool(detalle.get("todos_los_chats"))
    listado = dict(detalle.get("listado") or {})
    avance = dict(listado.get(str(agente["id"])) or {"pagina": 1, "encontrados": 0, "candidatos": []})
    candidatos = list(avance.get("candidatos") or [])

    conversaciones, siguiente = _conversaciones_de_agente(
        chatwoot, agente["id"], since, until, bandejas, PAGINAS_POR_CONTEO, int(avance["pagina"])
    )
    por_id = {int(c["id"]): c for c in conversaciones if c.get("id") is not None}
    ya_auditadas = store.conversaciones_auditadas(list(por_id))
    vistos = {int(c["id"]) for c in candidatos}
    candidatos.extend(
        {"id": cid, "created_at": por_id[cid].get("created_at"), "inbox_id": por_id[cid].get("inbox_id")}
        for cid in sorted(por_id)
        if cid not in ya_auditadas and cid not in vistos
    )
    encontrados = int(avance["encontrados"]) + len(por_id)
    tope = int(actual.get("chats_por_agente") or TOPE_TODOS_LOS_CHATS) if todos else chats_de_agente(actual, agente)

    if siguiente and not (todos and len(candidatos) >= tope):
        listado[str(agente["id"])] = {"pagina": siguiente, "encontrados": encontrados, "candidatos": candidatos}
        store.actualizar_lote(lote["id"], {"alcance_detalle": dict(detalle, listado=listado)})
        return f"{agente.get('nombre')}: {len(candidatos)} chats sin auditar listados; se sigue listando."

    if detalle.get("muestra_recomendada") and not agente.get("chats"):
        tope = muestra_recomendada(len(candidatos))
    if not todos:
        rng.shuffle(candidatos)
    elegidos, reserva = candidatos[:tope], ([] if todos else candidatos[tope:])
    store.insertar_chats([_fila_chat(lote, agente, c) for c in elegidos])
    reservas = dict(actual.get("reservas") or {})
    reservas[str(agente["id"])] = reserva
    listado.pop(str(agente["id"]), None)
    _marcar_muestreado(
        store, lote, agente, len(candidatos), len(elegidos),
        {"alcance_detalle": dict(detalle, listado=listado), "reservas": reservas},
    )
    return f"{agente.get('nombre')}: {len(elegidos)} chats elegidos de {len(candidatos)} sin auditar en el período."


def _muestrear_agente(store, lote, agente, chatwoot, rng):
    since, until = int(lote["since"]), int(lote["until"])
    detalle = lote.get("alcance_detalle") or {}
    bandejas = [int(b) for b in detalle.get("bandejas") or []]
    if detalle.get("todos_los_chats") or detalle.get("periodo_completo"):
        return _listar_todos_los_chats(store, lote, agente, chatwoot, since, until, bandejas, rng)
    conversaciones, _ = _conversaciones_de_agente(chatwoot, agente["id"], since, until, bandejas, MAX_PAGINAS_MUESTREO)

    # Otra pestaña pudo muestrear este agente mientras se listaban sus chats.
    if _agente_ya_muestreado(store, lote["id"], agente["id"]):
        return f"{agente.get('nombre')}: ya se eligieron sus chats en otra pestaña."

    por_id = {int(c["id"]): c for c in conversaciones if c.get("id") is not None}
    ya_auditadas = store.conversaciones_auditadas(list(por_id))
    disponibles = [por_id[cid] for cid in sorted(por_id) if cid not in ya_auditadas]
    rng.shuffle(disponibles)

    n = chats_de_agente(lote, agente)
    elegidas, reserva = disponibles[:n], disponibles[n:]
    store.insertar_chats([_fila_chat(lote, agente, c) for c in elegidas])

    actual = store.obtener_lote(lote["id"], con_reservas=True) or lote
    reservas = dict(actual.get("reservas") or {})
    reservas[str(agente["id"])] = [
        {"id": int(c["id"]), "created_at": c.get("created_at"), "inbox_id": c.get("inbox_id")} for c in reserva
    ]
    muestreados = [m for m in actual.get("agentes_muestreados") or [] if int(m["id"]) != int(agente["id"])]
    muestreados.append({"id": agente["id"], "encontrados": len(disponibles), "elegidos": len(elegidas)})
    cambios = {"agentes_muestreados": muestreados, "reservas": reservas}
    if len(muestreados) >= len(lote.get("agentes") or []):
        cambios["estado"] = "auditando"
    store.actualizar_lote(lote["id"], cambios)
    return f"{agente.get('nombre')}: {len(elegidas)} chats elegidos de {len(disponibles)} disponibles."


_PATRON_CONVERSACION = re.compile(r"conversations/(\d+)")


def ids_de_conversaciones(texto):
    """Números de conversación de un texto con enlaces de Chatwoot, «#123» o «123», sin repetir y en orden."""
    ids, invalidos = [], []
    for parte in re.split(r"[\s,;]+", texto or ""):
        if not parte:
            continue
        enlace = _PATRON_CONVERSACION.search(parte)
        valor = enlace.group(1) if enlace else parte.lstrip("#")
        if valor.isdigit() and int(valor) > 0:
            if int(valor) not in ids:
                ids.append(int(valor))
        else:
            invalidos.append(parte)
    return ids, invalidos


def crear_lote_especificos(
    store, *, conversaciones, config_ia, pauta_version=PAUTA_VERSION, en_cola=False, bandejas_nombres=None
):
    """Lote con los chats indicados: el agente de cada uno es el asignado en Chatwoot. No incluye llamadas."""
    conversaciones = [int(c) for c in conversaciones][:MAX_CHATS_ESPECIFICOS]
    if not conversaciones:
        raise AuditoriaChatsError("Indica al menos un chat (enlace o número de conversación).")
    detalle = {"conversaciones": conversaciones, "cargadas": 0, "omitidos": []}
    if bandejas_nombres:
        detalle["bandejas_nombres"] = {str(k): v for k, v in bandejas_nombres.items()}
    detalle = _detalle_pauta(store, detalle, pauta_version)
    ahora = int(datetime.now(timezone.utc).timestamp())
    cantidad = len(conversaciones)
    return store.crear_lote(
        {
            "etiqueta": f"Chats específicos · {cantidad} chat{'' if cantidad == 1 else 's'}",
            "since": ahora,
            "until": ahora,
            "alcance": "especificos",
            "alcance_detalle": detalle,
            "chats_por_agente": max(1, min(CHATS_POR_AGENTE_MAX, cantidad)),
            "agentes": [],
            "agentes_muestreados": [],
            "reservas": {},
            "estado": "muestreando",
            "modelo": config_ia.get("model", ""),
            "pauta_version": pauta_version,
            "en_cola": bool(en_cola),
            **({"llamadas_estado": "omitido"} if pauta_version in PAUTAS_QA else {}),
        }
    )


def es_lote_especifico(lote):
    return (lote or {}).get("alcance") == "especificos"


def _cargar_especificos(store, lote, chatwoot):
    """Consulta en Chatwoot los siguientes chats pedidos y los agrega al lote con su agente asignado."""
    detalle = dict(lote.get("alcance_detalle") or {})
    pedidas = [int(c) for c in detalle.get("conversaciones") or []]
    hecho = int(detalle.get("cargadas") or 0)
    tanda = pedidas[hecho : hecho + CARGAS_POR_PASO]
    omitidos = list(detalle.get("omitidos") or [])
    agentes = {int(a["id"]): a for a in lote.get("agentes") or []}
    ya_auditadas = store.conversaciones_auditadas(tanda)
    filas = []
    for cid in tanda:
        if cid in ya_auditadas:
            omitidos.append({"id": cid, "motivo": "ya se auditó en otro lote"})
            hecho += 1
            continue
        try:
            conversacion = chatwoot.conversacion(cid)
        except Exception as exc:
            if "404" not in str(exc):
                # Falla pasajera: se guarda lo avanzado y se reintenta este chat en el próximo paso.
                break
            omitidos.append({"id": cid, "motivo": "no se pudo leer en Chatwoot"})
            hecho += 1
            continue
        hecho += 1
        asignado = (conversacion.get("meta") or {}).get("assignee") or {}
        if asignado.get("id") is None:
            omitidos.append({"id": cid, "motivo": "sin agente asignado"})
            continue
        agente = agentes.setdefault(
            int(asignado["id"]), {"id": int(asignado["id"]), "nombre": asignado.get("name") or "", "turno": None}
        )
        filas.append(_fila_chat(lote, agente, conversacion))
    store.insertar_chats(filas)

    detalle.update(cargadas=hecho, omitidos=omitidos)
    cambios = {"alcance_detalle": detalle, "agentes": list(agentes.values())}
    if hecho >= len(pedidas):
        chats = store.listar_chats(lote["id"])
        fechas = [int(datetime.fromisoformat(c["conversacion_fecha"]).timestamp()) for c in chats if c.get("conversacion_fecha")]
        if fechas:
            cambios.update(since=min(fechas), until=max(fechas))
        por_agente = {}
        for chat in chats:
            por_agente[int(chat["agente_id"])] = por_agente.get(int(chat["agente_id"]), 0) + 1
        cambios["agentes_muestreados"] = [
            {"id": agente_id, "encontrados": n, "elegidos": n} for agente_id, n in por_agente.items()
        ]
        cambios["estado"] = "auditando"
    store.actualizar_lote(lote["id"], cambios)
    if hecho == int((lote.get("alcance_detalle") or {}).get("cargadas") or 0):
        return _respuesta(store, lote["id"], "error", f"No se pudo leer el chat #{tanda[0]} en Chatwoot; se reintentará.")
    return _respuesta(store, lote["id"], "muestreo", f"Chats cargados: {hecho} de {len(pedidas)}.")


def _reponer_desde_reserva(store, lote_id, chat, cantidad=1):
    lote = store.obtener_lote(lote_id, con_reservas=True)
    reservas = dict(lote.get("reservas") or {})
    clave = str(chat["agente_id"])
    cola = list(reservas.get(clave) or [])
    agente = {"id": chat["agente_id"], "nombre": chat.get("agente_nombre"), "turno": chat.get("turno")}
    if not cola:
        return
    while cola and cantidad > 0:
        candidata = cola.pop(0)
        cantidad -= store.insertar_chats([_fila_chat(lote, agente, candidata)])
    reservas[clave] = cola
    store.actualizar_lote(lote_id, {"reservas": reservas})


def _leer_chat(store, lote_id, chatwoot):
    chat = store.tomar_siguiente(lote_id, ("pendiente",), "procesando")
    if not chat:
        return None
    try:
        mensajes = chatwoot.mensajes_de_conversacion(chat["conversation_id"])
    except Exception as exc:
        store.actualizar_chat(chat["id"], {"estado": "pendiente"})
        return _respuesta(store, lote_id, "error", f"No se pudo leer el chat #{chat['conversation_id']}: {exc}")

    detalle = dict(chat.get("detalle") or {}, forma=forma_mensajes(mensajes))
    lote = store.obtener_lote(lote_id)
    es_qa = es_lote_qa(lote)
    muestra = _con_muestra_recomendada(lote, chat["agente_id"])
    motivo, texto, periodo = motivo_descarte(mensajes, chat.get("agente_id"), chat.get("agente_nombre"), es_qa)
    if motivo:
        detalle["motivo_descarte"] = motivo
        store.actualizar_chat(chat["id"], {"estado": "descartado", "transcripcion_tmp": None, "detalle": detalle})
        if muestra:
            _completar_muestra(store, lote, chat)
            return _respuesta(store, lote_id, "lectura", f"Chat #{chat['conversation_id']} {texto}; no cuenta.")
        _reponer_desde_reserva(store, lote_id, chat)
        return _respuesta(store, lote_id, "lectura", f"Chat #{chat['conversation_id']} {texto}; se reemplaza.")

    if es_qa:
        detalle.update(
            periodo=periodo,
            metricas=metricas_tiempos(mensajes, periodo, chat.get("agente_id"), chat.get("agente_nombre") or ""),
            ids=sorted(ids_mensajes(mensajes)),
        )
        detalle.pop("clasificacion", None)
        transcripcion = construir_transcripcion_v2(mensajes, _timezone())
    else:
        transcripcion = construir_transcripcion(mensajes, _timezone())
    store.actualizar_chat(chat["id"], {"estado": "leido", "transcripcion_tmp": transcripcion, "detalle": detalle})
    if muestra:
        _completar_muestra(store, lote, chat)
    return _respuesta(store, lote_id, "lectura", f"Chat #{chat['conversation_id']} leído.")


def _llamar_ia(mensajes, config_ia, uso=None):
    """Llama al modelo principal y, si está saturado o sin cupo, al de respaldo.

    Devuelve (datos, modelo usado). Si todos fallan, solo se informa límite diario cuando
    todos lo agotaron; si alguno falló por algo temporal, se espera y se reintenta.
    Los errores de configuración no pasan al respaldo: hay que corregirlos.
    Si se pasa el dict uso, se llena con los tokens que consumió la llamada.
    config_ia["vence"] (instante de `monotonic`) es hasta cuándo hay tiempo en esta petición: lo pone la
    cola, que hace varios pasos seguidos. Sin él, el paso dispone de todo el presupuesto.
    """
    modelos = [config_ia["model"]]
    respaldo = config_ia.get("model_respaldo")
    if respaldo and respaldo != config_ia["model"]:
        modelos.append(respaldo)

    # Vercel corta la petición a los 60 s: si el principal se quedaba esperando 60 s, el respaldo
    # nunca llegaba a intentarse y el chat quedaba «procesando». Se reparte el tiempo entre ambos.
    inicio = monotonic()
    vence = config_ia.get("vence") or inicio + PRESUPUESTO_IA_SEGUNDOS
    presupuesto = min(PRESUPUESTO_IA_SEGUNDOS, int(vence - inicio))
    por_modelo = max(presupuesto // len(modelos), min(presupuesto, TIMEOUT_IA_CORTO))
    errores = []
    for modelo in modelos:
        timeout = min(por_modelo, int(vence - monotonic())) if errores else por_modelo
        if timeout < TIMEOUT_IA_MINIMO:
            errores.append((modelo, IATemporalError("no quedó tiempo para llamarlo", esperar_segundos=5)))
            continue
        try:
            extra = {"uso": uso} if uso is not None else {}
            return completar_json(mensajes, dict(config_ia, model=modelo), timeout=timeout, **extra), modelo
        except IARateLimitError as exc:
            errores.append((modelo, exc))
    temporales = [e for _, e in errores if not e.diario]
    if len(errores) == 1:
        raise errores[0][1]
    detalle = " · ".join(f"{modelo}: {exc}" for modelo, exc in errores)
    if temporales:
        raise IATemporalError(f"Ningún modelo respondió ({detalle})", esperar_segundos=temporales[0].esperar_segundos)
    raise IARateLimitError(f"Todos los modelos agotaron su cupo diario ({detalle})", diario=True)


def _manejar_error_ia(store, lote_id, chat, exc, estado_previo):
    """Respuesta del paso cuando falla la IA; la fila vuelve a `estado_previo` salvo error final."""
    if isinstance(exc, IARateLimitError):
        store.actualizar_chat(chat["id"], {"estado": estado_previo})
        if exc.diario:
            store.actualizar_lote(lote_id, {"estado": "limite_diario"})
            return _respuesta(store, lote_id, "auditoria", str(exc))
        return _respuesta(store, lote_id, "espera", str(exc), esperar_segundos=exc.esperar_segundos)
    if isinstance(exc, IAConfigError):
        store.actualizar_chat(chat["id"], {"estado": estado_previo})
        return _respuesta(store, lote_id, "configuracion", str(exc))

    intentos = int(chat.get("intentos") or 0) + 1
    if intentos < MAX_INTENTOS_IA:
        store.actualizar_chat(chat["id"], {"estado": estado_previo, "intentos": intentos, "ia_error": str(exc)})
        return _respuesta(store, lote_id, "auditoria", f"Chat #{chat['conversation_id']}: se reintenta ({exc}).")
    store.actualizar_chat(
        chat["id"],
        {
            "estado": "error",
            "intentos": intentos,
            "ia_error": str(exc),
            "transcripcion_tmp": None,
            "por_revisar": True,
            "motivo_revision": "marcado",
        },
    )
    return _respuesta(store, lote_id, "auditoria", f"Chat #{chat['conversation_id']}: error de IA ({exc}).")


ERRORES_IA = (IARateLimitError, IAConfigError, ValueError, IARespuestaError)

CAMPOS_TOKENS = ("entrada", "salida", "razonamiento", "cache", "total")


def consumo_ia(chats):
    """Tokens que gastó la IA en los chats auditados: total, promedio por chat y promedio por llamada.

    None si ningún chat tiene datos (lotes anteriores o proveedor que no informa tokens).
    """
    con_tokens = [(c.get("ia_resultado") or {}).get("tokens") for c in chats]
    con_tokens = [t for t in con_tokens if t]
    if not con_tokens:
        return None
    resumen = {"chats": len(con_tokens), "total": 0}
    for paso in ("clasificacion", "evaluacion"):
        usos = [t[paso] for t in con_tokens if t.get(paso)]
        if usos:
            resumen[paso] = {campo: round(sum(int(u.get(campo) or 0) for u in usos) / len(usos)) for campo in CAMPOS_TOKENS}
        resumen["total"] += sum(int(u.get("total") or 0) for u in usos)
    resumen["por_chat"] = round(resumen["total"] / len(con_tokens))
    return resumen


INSTRUCCION_TANDA = (
    "\n\nSe envían varios chats, cada uno entre <chat id=\"N\"> y </chat>. Clasifica cada chat por separado, sin "
    "mezclar información entre ellos. En vez de un solo objeto, responde SOLO con un objeto JSON "
    "{\"chats\": {\"N\": objeto con la forma indicada}} con una entrada por cada id."
)


def _toca_clasificar(chats):
    """Se clasifica cuando hay una tanda completa de chats leídos o ya no quedan chats por leer."""
    leidos = sum(1 for c in chats if c.get("estado") == "leido")
    pendientes = sum(1 for c in chats if c.get("estado") == "pendiente")
    return leidos > 0 and (leidos >= CHATS_POR_CLASIFICACION or pendientes == 0)


def _respuestas_tanda(data):
    """{n: clasificación} de una respuesta por tandas; acepta {"chats": {n: …}} o {"chats": [{"id": n, …}]}."""
    por_id = data.get("chats") if isinstance(data, dict) else None
    if isinstance(por_id, list):
        por_id = {str(v.get("id")): v for v in por_id if isinstance(v, dict)}
    if not isinstance(por_id, dict):
        raise ValueError("La IA no devolvió la clasificación de los chats.")
    return {int(k): v for k, v in por_id.items() if str(k).strip().isdigit()}


def _clasificar_solo(store, chat, motivo):
    """El chat no salió bien en la tanda: vuelve a «leído» para clasificarlo solo, sin gastar un intento."""
    detalle = dict(chat.get("detalle") or {}, clasificar_solo=True)
    store.actualizar_chat(chat["id"], {"estado": "leido", "detalle": detalle, "ia_error": str(motivo)})


def _clasificar_chat(store, lote, config_ia):
    """Identifica el motivo de hasta CHATS_POR_CLASIFICACION chats leídos con una sola llamada a la IA.

    Con un solo chat se usa el mensaje de siempre. Un chat que no salió bien en una tanda se clasifica solo.
    """
    tanda = []
    while len(tanda) < max(1, CHATS_POR_CLASIFICACION):
        chat = store.tomar_siguiente(lote["id"], ("leido",), "procesando")
        if not chat:
            break
        if (chat.get("detalle") or {}).get("clasificar_solo"):
            if tanda:
                store.actualizar_chat(chat["id"], {"estado": "leido"})  # va solo en el paso siguiente
            else:
                tanda.append(chat)
            break
        tanda.append(chat)
    if not tanda:
        return None
    version = (lote.get("alcance_detalle") or {}).get("manual_version") or version_manual()
    pauta = pautas.pauta_de_lote(lote)
    try:
        indice = store.indice_manual(version)
        if pauta.es_manual:
            indice = pautas.indice_para_clasificar(pauta.rubrica, indice)
            construir = pautas.construir_mensajes_clasificacion
        else:
            construir = construir_mensajes_clasificacion
        if len(tanda) == 1:
            mensajes = construir(tanda[0].get("transcripcion_tmp") or "", indice)
        else:
            sistema = construir("", indice)[0]["content"] + INSTRUCCION_TANDA
            chats_texto = "\n\n".join(
                f'<chat id="{n}">\nTranscripción:\n{c.get("transcripcion_tmp") or ""}\n</chat>'
                for n, c in enumerate(tanda, 1)
            )
            mensajes = [{"role": "system", "content": sistema}, {"role": "user", "content": chats_texto}]
        uso = {}
        data, modelo = _llamar_ia(mensajes, config_ia, uso)
        respuestas = {1: data} if len(tanda) == 1 else _respuestas_tanda(data)
    except (ValueError, IARespuestaError) as exc:
        if len(tanda) == 1:
            return _manejar_error_ia(store, lote["id"], tanda[0], exc, "leido")
        for chat in tanda:
            _clasificar_solo(store, chat, exc)
        return _respuesta(store, lote["id"], "auditoria", f"La tanda no salió bien ({exc}); esos chats se clasifican de a uno.")
    except ERRORES_IA as exc:
        respuesta = None
        for chat in tanda:
            respuesta = _manejar_error_ia(store, lote["id"], chat, exc, "leido")
        return respuesta

    codigos = {s["codigo"] for s in indice}
    # Los tokens de la llamada se reparten entre los chats de la tanda.
    tokens = {k: round(int(v or 0) / len(tanda)) for k, v in uso.items()} if uso else {}
    listos = []
    for n, chat in enumerate(tanda, 1):
        try:
            clasificacion = validar_clasificacion(respuestas.get(n), codigos)
        except ValueError as exc:
            if len(tanda) == 1:
                return _manejar_error_ia(store, lote["id"], chat, exc, "leido")
            _clasificar_solo(store, chat, exc)
            continue
        clasificacion["modelo"] = modelo
        if tokens:
            clasificacion["tokens"] = tokens
        detalle = dict(chat.get("detalle") or {}, clasificacion=clasificacion)
        detalle.pop("clasificar_solo", None)
        store.actualizar_chat(chat["id"], {"estado": "clasificado", "detalle": detalle, "intentos": 0, "ia_error": None})
        listos.append(f"#{chat['conversation_id']}")
    texto = ", ".join(listos) if listos else "ninguno"
    return _respuesta(store, lote["id"], "auditoria", f"Motivo identificado: {texto}.")


def _evaluar_chat_qa(store, lote, config_ia):
    chat = store.tomar_siguiente(lote["id"], ("clasificado",), "procesando")
    if not chat:
        return None
    alcance = lote.get("alcance_detalle") or {}
    version = alcance.get("manual_version") or version_manual()
    detalle = chat.get("detalle") or {}
    clasificacion = detalle.get("clasificacion") or {}
    pauta = pautas.pauta_de_lote(lote)
    try:
        canal = (alcance.get("bandejas_nombres") or {}).get(str(detalle.get("bandeja_id")), "")
        datos = dict(
            transcripcion=chat.get("transcripcion_tmp") or "",
            agente_nombre=chat.get("agente_nombre"),
            canal=canal,
            clasificacion={k: v for k, v in clasificacion.items() if k not in ("modelo", "tokens")},
            metricas=detalle.get("metricas") or {},
            periodo=detalle.get("periodo") or {},
        )
        incidencias = []
        if pauta.es_manual:
            extra = clasificacion.get("secciones_extra") or []
            todas = store.secciones_manual(version, pautas.codigos_para_chat(pauta.rubrica, extra))
            secciones = pautas.secciones_para_chat(pauta.rubrica, todas, extra)
            dia = incidencias_sistema.dia_local(chat.get("conversacion_fecha"), _obtener_timezone(_timezone()))
            incidencias = incidencias_sistema.para_fecha(incidencias_sistema.leer(store), dia)
            mensajes = pautas.construir_mensajes_evaluacion(pauta=pauta, secciones=secciones, incidencias=incidencias,
                                                            **datos)
        else:
            indice = store.indice_manual(version)
            generales, procedimientos, extra = codigos_para(clasificacion, [s["codigo"] for s in indice])
            secciones = seleccionar_secciones(
                clasificacion, store.secciones_manual(version, generales + procedimientos + extra)
            )
            mensajes = construir_mensajes_evaluacion(secciones=secciones, **datos)
        uso = {}
        data, modelo = _llamar_ia(mensajes, config_ia, uso)
        if pauta.es_manual:
            resultado = pautas.validar_evaluacion(data, set(detalle.get("ids") or []), pauta, datos["metricas"])
        else:
            resultado = validar_evaluacion(data, set(detalle.get("ids") or []))
    except ERRORES_IA as exc:
        return _manejar_error_ia(store, lote["id"], chat, exc, "clasificado")

    resultado.update(
        pauta.calcular(
            resultados_criterios(resultado), 0, len(resultado["fallas_criticas"]),
            resultado.get("falta_evidencia_esencial", False),
        )
    )
    resultado.update(modelo=modelo, pauta_version=pauta.version, secciones=[s["codigo"] for s in secciones])
    tokens = {k: v for k, v in (("clasificacion", clasificacion.get("tokens")), ("evaluacion", uso)) if v}
    if tokens:
        resultado["tokens"] = tokens
    if pauta.es_manual:
        resultado["incidencias_sistema"] = incidencias
    marcado = pauta.requiere_revision(resultado)
    store.actualizar_chat(
        chat["id"],
        {
            "estado": "auditado",
            "ia_resultado": resultado,
            "ia_qa": resultado["qa"],
            "ia_estado": resultado["estado"],
            "ia_nota": None,
            "ia_satisfaccion": resultado["satisfaccion_cliente"],
            "ia_error": None,
            "transcripcion_tmp": None,
            "por_revisar": marcado,
            "motivo_revision": "marcado" if marcado else None,
        },
    )
    return _respuesta(store, lote["id"], "auditoria", f"Chat #{chat['conversation_id']} auditado.")


def _auditar_chat(store, lote_id, config_ia):
    chat = store.tomar_siguiente(lote_id, ("leido",), "procesando")
    if not chat:
        return None
    try:
        uso = {}
        data, modelo = _llamar_ia(
            construir_mensajes(chat.get("transcripcion_tmp") or "", chat.get("agente_nombre")), config_ia, uso
        )
        resultado = validar_resultado(data)
        resultado["modelo"] = modelo
        if uso:
            resultado["tokens"] = {"evaluacion": uso}
    except ERRORES_IA as exc:
        return _manejar_error_ia(store, lote_id, chat, exc, "leido")

    marcado = requiere_revision(resultado, hubo_error=False)
    store.actualizar_chat(
        chat["id"],
        {
            "estado": "auditado",
            "ia_resultado": resultado,
            "ia_nota": resultado["nota_global"],
            "ia_satisfaccion": resultado["satisfaccion_cliente"],
            "ia_error": None,
            "transcripcion_tmp": None,
            "por_revisar": marcado,
            "motivo_revision": "marcado" if marcado else None,
        },
    )
    return _respuesta(store, lote_id, "auditoria", f"Chat #{chat['conversation_id']} auditado.")


def _finalizar(store, lote_id, chats, rng):
    ya_hay_control = any(c.get("motivo_revision") == "control" for c in chats)
    sin_marcar = [c for c in chats if c.get("estado") == "auditado" and not c.get("por_revisar")]
    if sin_marcar and not ya_hay_control:
        cantidad = max(1, round(len(sin_marcar) * PORCENTAJE_CONTROL))
        for chat in rng.sample(sin_marcar, cantidad):
            store.actualizar_chat(chat["id"], {"por_revisar": True, "motivo_revision": "control"})
    hay_errores = any(c.get("estado") == "error" for c in chats)
    store.actualizar_lote(lote_id, {"estado": "con_errores" if hay_errores else "completado"})
    return _respuesta(store, lote_id, "fin", "Lote terminado.")


# ---------------------------------------------------------------------------
# Llamadas de Multiadmin (solo lotes QA-1.1)
# ---------------------------------------------------------------------------

# «omitido»: el lote se creó para auditar solo chats.
LLAMADAS_TERMINADAS = ("listo", "error", "omitido")
DETALLES_POR_PASO = 15
SEGUNDOS_DIA = 86400


def llamadas_pendientes(lote):
    return es_lote_qa(lote) and (lote.get("llamadas_estado") or "pendiente") not in LLAMADAS_TERMINADAS


def _dias_lote(lote):
    inicio, fin = int(lote["since"]), int(lote["until"])
    return [(d, min(d + SEGUNDOS_DIA - 1, fin)) for d in range(inicio, fin + 1, SEGUNDOS_DIA)]


def _error_llamadas(store, lote_id, exc):
    store.actualizar_lote(lote_id, {"llamadas_estado": "error", "llamadas_error": str(exc)})
    return _respuesta(store, lote_id, "llamadas", f"No se pudieron traer las llamadas: {exc}")


def _traer_dia(store, lote, multiadmin):
    progreso = dict(lote.get("llamadas_progreso") or {})
    dias = _dias_lote(lote)
    dia = int(progreso.get("dia") or 0)
    if dia >= len(dias):
        store.actualizar_lote(lote["id"], {"llamadas_estado": "detallando"})
        return _respuesta(store, lote["id"], "llamadas", "Llamadas del rango listas; leyendo su detalle.")

    desde, hasta = dias[dia]
    items = multiadmin.listar_llamadas(desde * 1000, hasta * 1000 + 999)
    guardados = {n: v.get("chatwoot_agente_id") for n, v in store.emparejamientos().items()}
    nombres = {str(i.get("agentNumber") or "").strip() for i in items} - {""}
    mapa = emparejar(lote.get("agentes") or [], nombres, guardados)
    # Se guarda el emparejamiento automático la primera vez: así un nombre no cambia de dueño
    # entre días cuando aparece otro agente con el mismo primer nombre.
    for nombre, agente_id in mapa.items():
        if nombre not in guardados:
            store.guardar_emparejamiento(nombre, agente_id, manual=False)

    filas, sin_emparejar = [], dict(lote.get("llamadas_sin_emparejar") or {})
    for item in items:
        nombre = str(item.get("agentNumber") or "").strip()
        if nombre in mapa:
            filas.append(dict(normalizar_llamada_resumen(item), agente_id=mapa[nombre]))
        elif nombre and guardados.get(nombre) is None:
            sin_emparejar[nombre] = int(sin_emparejar.get(nombre) or 0) + 1
    store.guardar_llamadas(lote["id"], filas)
    progreso["dia"] = dia + 1
    store.actualizar_lote(
        lote["id"],
        {"llamadas_estado": "trayendo", "llamadas_progreso": progreso, "llamadas_sin_emparejar": sin_emparejar},
    )
    return _respuesta(store, lote["id"], "llamadas", f"Llamadas del día {dia + 1} de {len(dias)}: {len(filas)} de los agentes del lote.")


def _detallar(store, lote, multiadmin):
    pendientes = store.listar_llamadas(lote["id"], solo_sin_detalle=True)
    if not pendientes:
        store.actualizar_lote(lote["id"], {"llamadas_estado": "resumiendo"})
        return _respuesta(store, lote["id"], "llamadas", "Detalle de llamadas completo.")
    tanda = pendientes[:DETALLES_POR_PASO]
    for llamada in tanda:
        try:
            detalle = multiadmin.detalle_llamada(llamada["linea"], llamada["record_key"])
        except MultiadminLlamadasError as exc:
            # Una llamada sin detalle (404, borrada…) no debe bloquear las demás; los errores del
            # servidor o de conexión sí detienen el paso y se pueden reanudar.
            if exc.status is None or exc.status >= 500 or exc.status in (401, 403):
                raise
            store.actualizar_llamada(llamada["id"], {"detalle_ok": True, "detalle_error": str(exc)})
            continue
        store.actualizar_llamada(llamada["id"], cambios_detalle(detalle))
    return _respuesta(store, lote["id"], "llamadas", f"Detalle de {len(tanda)} llamadas ({len(pendientes) - len(tanda)} por leer).")


def _resumir_agente(store, lote, config_ia):
    feedback = dict(lote.get("feedback_llamadas") or {})
    llamadas = store.listar_llamadas(lote["id"])
    nombres = {int(a["id"]): a.get("nombre", "") for a in lote.get("agentes") or []}
    por_agente = {}
    for llamada in llamadas:
        por_agente.setdefault(int(llamada["agente_id"]), []).append(llamada)
    pendientes = [a for a in por_agente if str(a) not in feedback]
    if not pendientes or not config_ia.get("activa"):
        store.actualizar_lote(lote["id"], {"llamadas_estado": "listo"})
        return None

    agente_id = pendientes[0]
    propias = por_agente[agente_id]
    progreso = dict(lote.get("llamadas_progreso") or {})
    intentos = dict(progreso.get("intentos") or {})
    try:
        data, modelo = _llamar_ia(construir_mensajes_resumen_llamadas(nombres.get(agente_id, ""), propias), config_ia)
        resumen = validar_resumen_llamadas(data, {l["ticket_id"] for l in propias if l.get("ticket_id") is not None})
        resumen["modelo"] = modelo
    except IARateLimitError as exc:
        if exc.diario:
            store.actualizar_lote(lote["id"], {"estado": "limite_diario"})
            return _respuesta(store, lote["id"], "auditoria", str(exc))
        return _respuesta(store, lote["id"], "espera", str(exc), esperar_segundos=exc.esperar_segundos)
    except IAConfigError as exc:
        return _respuesta(store, lote["id"], "configuracion", str(exc))
    except (ValueError, IARespuestaError) as exc:
        intentos[str(agente_id)] = int(intentos.get(str(agente_id)) or 0) + 1
        if intentos[str(agente_id)] < MAX_INTENTOS_IA:
            progreso["intentos"] = intentos
            store.actualizar_lote(lote["id"], {"llamadas_progreso": progreso})
            return _respuesta(store, lote["id"], "auditoria", f"Resumen de llamadas: se reintenta ({exc}).")
        resumen = {"error": str(exc)}

    feedback[str(agente_id)] = resumen
    store.actualizar_lote(lote["id"], {"feedback_llamadas": feedback})
    return _respuesta(store, lote["id"], "auditoria", f"Resumen de llamadas de {nombres.get(agente_id, agente_id)} listo.")


def _faltan_resumenes(lote, estados):
    """Hay agentes con chats auditados sin resumen (ni error guardado): recién ahí se bajan los chats completos."""
    hechos = ((lote or {}).get("alcance_detalle") or {}).get("resumen_chats") or {}
    return any(
        c.get("estado") in ESTADOS_AUDITADOS and str(int(c.get("agente_id") or 0)) not in hechos for c in estados
    )


def _resumir_chats_agente(store, lote_id, chats, config_ia):
    """Resume con IA el feedback de los chats de un agente (uno por paso). None si ya están todos."""
    lote = store.obtener_lote(lote_id) or {}
    detalle = dict(lote.get("alcance_detalle") or {})
    hechos = dict(detalle.get("resumen_chats") or {})
    por_agente = {}
    for chat in chats:
        if chat.get("estado") in ESTADOS_AUDITADOS and (chat.get("ia_resultado") or {}).get("criterios"):
            por_agente.setdefault(int(chat["agente_id"]), []).append(chat)
    pendientes = [a for a in por_agente if str(a) not in hechos]
    if not pendientes:
        return None

    agente_id = pendientes[0]
    propios = por_agente[agente_id]
    nombre = propios[0].get("agente_nombre") or str(agente_id)
    intentos = dict(detalle.get("resumen_chats_intentos") or {})
    refs = {int(c["conversation_id"]): _ref_chat(c) for c in propios if c.get("conversation_id") is not None}
    try:
        mensajes = resumen_chats.construir_mensajes_resumen_chats(
            nombre, propios, nota_media=_media(qa_consolidado(c) for c in propios)
        )
        data, modelo = _llamar_ia(mensajes, config_ia)
        resumen = resumen_chats.validar_resumen_chats(data, refs)
        resumen["modelo"] = modelo
    except IARateLimitError as exc:
        if exc.diario:
            store.actualizar_lote(lote_id, {"estado": "limite_diario"})
            return _respuesta(store, lote_id, "auditoria", str(exc))
        return _respuesta(store, lote_id, "espera", str(exc), esperar_segundos=exc.esperar_segundos)
    except IAConfigError as exc:
        return _respuesta(store, lote_id, "configuracion", str(exc))
    except (ValueError, IARespuestaError) as exc:
        intentos[str(agente_id)] = int(intentos.get(str(agente_id)) or 0) + 1
        if intentos[str(agente_id)] < MAX_INTENTOS_IA:
            store.actualizar_lote(lote_id, {"alcance_detalle": dict(detalle, resumen_chats_intentos=intentos)})
            return _respuesta(store, lote_id, "auditoria", f"Resumen de chats de {nombre}: se reintenta ({exc}).")
        resumen = {"error": str(exc)}

    hechos[str(agente_id)] = resumen
    store.actualizar_lote(lote_id, {"alcance_detalle": dict(detalle, resumen_chats=hechos)})
    return _respuesta(store, lote_id, "auditoria", f"Resumen de chats de {nombre} listo.")


def regenerar_resumen_chats(store, lote_id):
    """Borra los resúmenes por agente y deja el lote para que el siguiente procesamiento los vuelva a pedir."""
    lote = store.obtener_lote(lote_id)
    if not lote or not es_lote_qa(lote):
        return False
    detalle = {k: v for k, v in (lote.get("alcance_detalle") or {}).items()
               if k not in ("resumen_chats", "resumen_chats_intentos")}
    cambios = {"alcance_detalle": detalle}
    if lote.get("estado") in ("completado", "con_errores"):
        cambios["estado"] = "auditando"
    store.actualizar_lote(lote_id, cambios)
    return True


def _paso_llamadas(store, lote, multiadmin, config_ia, chats_pendientes):
    """Un paso de llamadas o None si no hay nada que hacer ahora (los chats van primero en el resumen)."""
    estado = lote.get("llamadas_estado") or "pendiente"
    try:
        if estado in ("pendiente", "trayendo"):
            return _traer_dia(store, lote, multiadmin)
        if estado == "detallando":
            return _detallar(store, lote, multiadmin)
    except MultiadminLlamadasError as exc:
        return _error_llamadas(store, lote["id"], exc)
    if estado == "resumiendo" and not chats_pendientes:
        return _resumir_agente(store, lote, config_ia)
    return None


def reanudar_llamadas(store, lote_id):
    """Tras un error, sigue donde quedó: no vuelve a traer los días ya traídos."""
    lote = store.obtener_lote(lote_id) or {}
    dia = int((lote.get("llamadas_progreso") or {}).get("dia") or 0)
    estado = "detallando" if dia >= len(_dias_lote(lote)) else "trayendo"
    store.actualizar_lote(lote_id, {"llamadas_estado": estado, "llamadas_error": None})


def emparejar_a_mano(store, lote_id, nombre, agente_id):
    """Asigna un nombre de Multiadmin a un agente y rehace las llamadas de los agentes afectados."""
    afectados = {int(l["agente_id"]) for l in store.listar_llamadas(lote_id) if l.get("agent_number") == nombre}
    store.guardar_emparejamiento(nombre, agente_id, manual=True)
    for anterior in afectados - {int(agente_id)}:
        reiniciar_llamadas(store, lote_id, agente_id=anterior)
    reiniciar_llamadas(store, lote_id, agente_id=agente_id)


def reiniciar_llamadas(store, lote_id, agente_id=None):
    """Vuelve a traer las llamadas (todas o las de un agente) y rehace el resumen afectado."""
    lote = store.obtener_lote(lote_id) or {}
    store.borrar_llamadas(lote_id, agente_id)
    feedback = dict(lote.get("feedback_llamadas") or {})
    if agente_id is None:
        feedback = {}
    else:
        feedback.pop(str(agente_id), None)
    store.actualizar_lote(
        lote_id,
        {
            # «trayendo» (no «pendiente»): el lote deja de verse terminado y el bucle de pasos las trae.
            "llamadas_estado": "trayendo",
            "llamadas_progreso": None,
            "llamadas_error": None,
            "llamadas_sin_emparejar": {},
            "feedback_llamadas": feedback,
        },
    )


def ejecutar_paso(store, lote_id, chatwoot, config_ia, rng=None, multiadmin=None):
    rng = rng or random.Random()
    multiadmin = multiadmin or multiadmin_llamadas
    lote = store.obtener_lote(lote_id)
    if not lote:
        raise AuditoriaChatsError("El lote no existe.")
    if lote.get("estado") in ("completado", "con_errores") and not any(
        c.get("estado") in ESTADOS_PENDIENTES for c in store.listar_estados_chats(lote_id)
    ):
        if llamadas_pendientes(lote):
            respuesta = _paso_llamadas(store, lote, multiadmin, config_ia, chats_pendientes=False)
            if respuesta:
                return respuesta
        return _respuesta(store, lote_id, "fin", "Lote terminado.")
    if lote.get("estado") == "limite_diario":
        store.actualizar_lote(lote_id, {"estado": "auditando"})
        lote = store.obtener_lote(lote_id)

    _recuperar_abandonados(store, store.listar_estados_chats(lote_id))

    if es_lote_especifico(lote) and lote.get("estado") == "muestreando":
        return _cargar_especificos(store, lote, chatwoot)

    muestreados = {int(m["id"]) for m in lote.get("agentes_muestreados") or []}
    pendientes_muestreo = [a for a in lote.get("agentes") or [] if int(a["id"]) not in muestreados]
    if pendientes_muestreo:
        try:
            mensaje = _muestrear_agente(store, lote, pendientes_muestreo[0], chatwoot, rng)
        except Exception as exc:
            return _respuesta(store, lote_id, "error", f"No se pudieron listar los chats de {pendientes_muestreo[0].get('nombre')}: {exc}")
        return _respuesta(store, lote_id, "muestreo", mensaje)

    if lote.get("estado") == "muestreando":
        store.actualizar_lote(lote_id, {"estado": "auditando"})

    if es_lote_qa(lote) and (lote.get("llamadas_estado") or "pendiente") in ("pendiente", "trayendo", "detallando"):
        respuesta = _paso_llamadas(store, lote, multiadmin, config_ia, chats_pendientes=True)
        if respuesta:
            return respuesta

    if config_ia.get("activa"):
        # Otra pestaña puede llevarse el último chat leído: entonces se sigue con la lectura.
        # En la pauta QA cada paso hace como mucho una llamada: evaluar o, si no hay, clasificar.
        if es_lote_qa(lote):
            # Antes de clasificar se leen chats hasta juntar una tanda (o hasta que no queden por leer).
            respuesta = _evaluar_chat_qa(store, lote, config_ia) or (
                _clasificar_chat(store, lote, config_ia) if _toca_clasificar(store.listar_estados_chats(lote_id)) else None
            )
        else:
            respuesta = _auditar_chat(store, lote_id, config_ia)
        if respuesta:
            return respuesta

    respuesta = _leer_chat(store, lote_id, chatwoot)
    if respuesta:
        return respuesta

    estados = store.listar_estados_chats(lote_id)
    if any(c.get("estado") == "procesando" for c in estados):
        return _respuesta(store, lote_id, "espera", "Hay un chat en proceso en otra pestaña.", esperar_segundos=5)
    if any(c.get("estado") in ("leido", "clasificado") for c in estados):
        return _respuesta(
            store, lote_id, "configuracion", "Configura AUDITORIA_CHATS_AI_API_KEY para auditar los chats leídos."
        )
    # Los chats completos (con el resultado de la IA) solo se descargan para resumir y para cerrar el lote.
    chats = None
    if es_lote_qa(lote) and config_ia.get("activa") and _faltan_resumenes(store.obtener_lote(lote_id), estados):
        chats = store.listar_chats(lote_id)
        respuesta = _resumir_chats_agente(store, lote_id, chats, config_ia)
        if respuesta:
            return respuesta
    if llamadas_pendientes(lote):
        respuesta = _paso_llamadas(store, store.obtener_lote(lote_id), multiadmin, config_ia, chats_pendientes=False)
        if respuesta:
            return respuesta
    return _finalizar(store, lote_id, chats if chats is not None else store.listar_chats(lote_id), rng)


# ---------------------------------------------------------------------------
# Resúmenes y exportación
# ---------------------------------------------------------------------------


def nota_efectiva(chat):
    if chat.get("nota_final") is not None:
        return chat["nota_final"]
    return chat.get("ia_nota")


def qa_efectivo(chat):
    """QA del revisor si existe; si no, el de la IA (pauta QA-1.1)."""
    valor = chat.get("qa_final") if chat.get("qa_final") is not None else chat.get("ia_qa")
    return float(valor) if valor is not None else None


def estado_efectivo(chat):
    return chat.get("estado_final") or chat.get("ia_estado")


def qa_consolidado(chat):
    """QA que entra en promedios y rankings: una nota provisional (cobertura o evidencia insuficiente) no cuenta."""
    return None if estado_efectivo(chat) == "provisional" else qa_efectivo(chat)


def criterios_efectivos(chat):
    """Resultado por criterio con las correcciones del revisor aplicadas."""
    criterios = resultados_criterios(chat.get("ia_resultado"))
    criterios.update((chat.get("revision") or {}).get("criterios") or {})
    return criterios


def _conteo_estados(grupo, pauta=None):
    conteo = {clave: 0 for clave in (pauta or pautas.PAUTA_QA).estados}
    for chat in grupo:
        estado = estado_efectivo(chat)
        if estado in conteo and chat.get("estado") in ESTADOS_AUDITADOS:
            conteo[estado] += 1
    return conteo


def _satisfaccion_efectiva(chat):
    return chat.get("satisfaccion_final") or chat.get("ia_satisfaccion")


def _media(valores):
    valores = [v for v in valores if v is not None]
    return round(sum(valores) / len(valores), 1) if valores else None


def _porcentaje(parte, total):
    return round(parte * 100 / total, 1) if total else 0.0


def resumen_por_agente(chats, pauta=None):
    grupos = {}
    for chat in chats:
        if chat.get("estado") == "descartado":
            continue
        grupos.setdefault(chat.get("agente_id"), []).append(chat)

    filas = []
    for agente_id, grupo in grupos.items():
        satisfacciones = [s for s in (_satisfaccion_efectiva(c) for c in grupo) if s]
        filas.append(
            {
                "agente_id": agente_id,
                "agente_nombre": grupo[0].get("agente_nombre", ""),
                "chats": len(grupo),
                "nota_ia_media": _media(c.get("ia_nota") for c in grupo),
                "nota_efectiva_media": _media(nota_efectiva(c) for c in grupo),
                "pct_satisfechos": _porcentaje(sum(1 for s in satisfacciones if s == "satisfecho"), len(satisfacciones)),
                "por_revisar": sum(1 for c in grupo if c.get("por_revisar") and c.get("estado") != "revisado"),
                "revisados": sum(1 for c in grupo if c.get("estado") == "revisado"),
                "errores": sum(1 for c in grupo if c.get("estado") == "error"),
                "qa_media": _media(qa_consolidado(c) for c in grupo),
                "estados": _conteo_estados(grupo, pauta),
            }
        )
    return sorted(filas, key=lambda f: _normalizar_nombre(f["agente_nombre"]))


VALORACIONES = {"buena": "Buena atención", "regular": "Atención regular", "mala": "Mala atención"}
MAX_CRITERIOS_FEEDBACK = 3
MAX_TEXTOS_FEEDBACK = 8


def valoracion(chat):
    """Veredicto simple de la atención según la nota efectiva: 4-5 buena, 3 regular, 1-2 mala."""
    nota = nota_efectiva(chat)
    if nota is None:
        return None
    if nota >= 4:
        return "buena"
    return "regular" if nota == 3 else "mala"


def _textos_unicos(listas, maximo=MAX_TEXTOS_FEEDBACK):
    vistos, salida = set(), []
    for lista in listas:
        for texto in lista or []:
            texto = " ".join(str(texto or "").split())
            clave = texto.lower()
            if texto and clave not in vistos:
                vistos.add(clave)
                salida.append(texto)
    return salida[:maximo]


def feedback_por_agente(chats):
    """Puntos fuertes, áreas de mejora y comentarios de cada agente para darle feedback."""
    grupos = {}
    for chat in chats:
        if chat.get("estado") in ESTADOS_AUDITADOS and nota_efectiva(chat) is not None:
            grupos.setdefault(chat.get("agente_id"), []).append(chat)

    filas = []
    for agente_id, grupo in grupos.items():
        resultados = [c.get("ia_resultado") or {} for c in grupo]
        criterios = []
        for clave, etiqueta in CRITERIOS:
            media = _media((r.get("criterios") or {}).get(clave) for r in resultados)
            if media is not None:
                criterios.append({"clave": clave, "etiqueta": etiqueta, "media": media})
        valoraciones = {clave: 0 for clave in VALORACIONES}
        for chat in grupo:
            valoraciones[valoracion(chat)] += 1
        filas.append(
            {
                "agente_id": agente_id,
                "agente_nombre": grupo[0].get("agente_nombre", ""),
                "auditados": len(grupo),
                "nota_media": _media(nota_efectiva(c) for c in grupo),
                "valoraciones": valoraciones,
                "puntos_fuertes": sorted(
                    (c for c in criterios if c["media"] >= 4), key=lambda c: -c["media"]
                )[:MAX_CRITERIOS_FEEDBACK],
                "areas_mejora": sorted(
                    (c for c in criterios if c["media"] < 4), key=lambda c: c["media"]
                )[:MAX_CRITERIOS_FEEDBACK],
                "fortalezas": _textos_unicos(r.get("fortalezas") for r in resultados),
                "mejoras": _textos_unicos(r.get("mejoras") for r in resultados),
                "comentarios": _textos_unicos([c.get("comentario_revisor")] for c in grupo),
            }
        )
    return sorted(filas, key=lambda f: _normalizar_nombre(f["agente_nombre"]))


CORTE_PUNTO_FUERTE = 80
RESULTADOS_A_MEJORAR = ("no_cumple", "parcial")


def _ref_chat(chat):
    return {"id": chat.get("id"), "conversation_id": chat.get("conversation_id")}


def _textos_con_chats(grupo, clave, maximo=MAX_TEXTOS_FEEDBACK):
    """Textos de la IA sin duplicados (sin distinguir mayúsculas), con los chats donde aparecen."""
    por_clave = {}
    for chat in grupo:
        for texto in (chat.get("ia_resultado") or {}).get(clave) or []:
            texto = " ".join(str(texto or "").split())
            if not texto:
                continue
            item = por_clave.setdefault(texto.lower(), {"texto": texto, "chats": []})
            if _ref_chat(chat) not in item["chats"]:
                item["chats"].append(_ref_chat(chat))
    return list(por_clave.values())[:maximo]


def feedback_por_agente_qa(chats, pauta=None):
    """Feedback por agente con la rúbrica del lote: % de cumplimiento por criterio sobre lo verificable.

    Con la rúbrica del manual, cada criterio junta sus verificaciones (V1, V2…)."""
    pauta = pauta or pautas.PAUTA_QA
    grupos = {}
    for chat in chats:
        if chat.get("estado") in ESTADOS_AUDITADOS and (chat.get("ia_resultado") or {}).get("criterios"):
            grupos.setdefault(chat.get("agente_id"), []).append(chat)

    filas = []
    for agente_id, grupo in grupos.items():
        por_chat = [criterios_efectivos(c) for c in grupo]
        criterios = []
        for criterio in pauta.grupos:
            codigos = [i["codigo"] for i in pauta.items if i["grupo"] == criterio["codigo"]]
            valores = [pauta.valores[r[c]] for r in por_chat for c in codigos if r.get(c) in pauta.valores]
            if valores:
                criterios.append(
                    {
                        "codigo": criterio["codigo"],
                        "etiqueta": criterio["etiqueta"].split(" ", 1)[-1],
                        "pct": round(sum(valores) * 100 / len(valores), 1),
                        "chats": [
                            _ref_chat(chat)
                            for chat, r in zip(grupo, por_chat)
                            if any(r.get(c) in RESULTADOS_A_MEJORAR for c in codigos)
                        ],
                    }
                )
        fallas_confirmadas = sum(
            1 for c in grupo for v in ((c.get("revision") or {}).get("fallas") or {}).values() if v == "confirmada"
        )
        filas.append(
            {
                "agente_id": agente_id,
                "agente_nombre": grupo[0].get("agente_nombre", ""),
                "auditados": len(grupo),
                "qa_media": _media(qa_consolidado(c) for c in grupo),
                "estados": _conteo_estados(grupo, pauta),
                "fallas_confirmadas": fallas_confirmadas,
                "puntos_fuertes": sorted(
                    (c for c in criterios if c["pct"] >= CORTE_PUNTO_FUERTE), key=lambda c: -c["pct"]
                )[:MAX_CRITERIOS_FEEDBACK],
                "areas_mejora": sorted(
                    (c for c in criterios if c["pct"] < CORTE_PUNTO_FUERTE), key=lambda c: c["pct"]
                )[:MAX_CRITERIOS_FEEDBACK],
                "cumplimientos": _textos_con_chats(grupo, "cumplimientos"),
                "incumplimientos": _textos_con_chats(grupo, "incumplimientos"),
                "recomendaciones": _textos_con_chats(grupo, "recomendaciones"),
                "comentarios": _textos_unicos([c.get("comentario_revisor")] for c in grupo),
            }
        )
    return sorted(filas, key=lambda f: _normalizar_nombre(f["agente_nombre"]))


def _lunes_local(fecha_iso, tz):
    fecha = datetime.fromisoformat(str(fecha_iso)).astimezone(tz).date()
    return fecha - timedelta(days=fecha.weekday())


def historial_semanal(chats, tz_name):
    tz = _obtener_timezone(tz_name)
    grupos = {}
    for chat in chats:
        if chat.get("estado") not in ESTADOS_AUDITADOS or (nota_efectiva(chat) is None and qa_efectivo(chat) is None):
            continue
        if not chat.get("conversacion_fecha"):
            continue
        clave = (chat.get("agente_id"), _lunes_local(chat["conversacion_fecha"], tz))
        grupos.setdefault(clave, []).append(chat)

    filas = []
    for (agente_id, lunes), grupo in grupos.items():
        filas.append(
            {
                "agente_id": agente_id,
                "agente_nombre": grupo[0].get("agente_nombre", ""),
                "semana": lunes.isoformat(),
                "chats": len(grupo),
                "nota_efectiva_media": _media(nota_efectiva(c) for c in grupo),
                "pct_revisado": _porcentaje(sum(1 for c in grupo if c.get("estado") == "revisado"), len(grupo)),
                "qa_media": _media(qa_consolidado(c) for c in grupo),
            }
        )
    return sorted(filas, key=lambda f: (_normalizar_nombre(f["agente_nombre"]), f["semana"]))


def _celda_segura(valor):
    """Evita que una hoja de cálculo interprete un texto como fórmula."""
    if isinstance(valor, str) and valor[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + valor
    return valor


def _texto_fallas(chat):
    resultado = chat.get("ia_resultado") or {}
    revisadas = (chat.get("revision") or {}).get("fallas") or {}
    return ", ".join(
        f"{f['codigo']} ({revisadas.get(f['codigo'], f.get('estado', 'sospechosa'))})"
        for f in resultado.get("fallas_criticas") or []
    )


def _filas_csv_qa(chats, url_conversacion=None, pauta=None):
    pauta = pauta or pautas.PAUTA_QA
    columnas = [
        "Conversación", "Enlace", "Agente", "Turno", "Fecha", "Estado", "Motivo",
        "Secciones del caso" if pauta.es_manual else "Procedimientos",
        "Nota IA" if pauta.es_manual else "QA IA", "% cobertura" if pauta.es_manual else "% verificable",
        "Estado IA", "Nota final" if pauta.es_manual else "QA final", "Estado final",
        *[item["etiqueta"] for item in pauta.items],
        "Fallas críticas", "Resolución", "Satisfacción IA", "Satisfacción final", "Revisor", "Comentario", "Resumen IA",
    ]

    def vacio_si_none(valor):
        return "" if valor is None else valor

    filas = []
    for chat in chats:
        if chat.get("estado") == "descartado":
            continue
        resultado = chat.get("ia_resultado") or {}
        clasificacion = (chat.get("detalle") or {}).get("clasificacion") or {}
        criterios = criterios_efectivos(chat)
        filas.append(
            [
                chat.get("conversation_id"),
                url_conversacion(chat["conversation_id"]) if url_conversacion else "",
                chat.get("agente_nombre", ""),
                chat.get("turno") or "",
                chat.get("conversacion_fecha") or "",
                chat.get("estado", ""),
                clasificacion.get("motivo_principal", ""),
                ", ".join(clasificacion.get("secciones_extra" if pauta.es_manual else "procedimientos") or []),
                vacio_si_none(chat.get("ia_qa")),
                vacio_si_none(resultado.get("pct_verificable")),
                pauta.etiqueta_estado(chat.get("ia_estado")),
                vacio_si_none(chat.get("qa_final")),
                pauta.etiqueta_estado(chat.get("estado_final")),
                *[pauta.etiquetas_resultados.get(criterios.get(i["codigo"]), "") for i in pauta.items],
                _texto_fallas(chat),
                resultado.get("estado_resolucion", ""),
                chat.get("ia_satisfaccion") or "",
                chat.get("satisfaccion_final") or "",
                chat.get("revisor") or "",
                chat.get("comentario_revisor") or "",
                resultado.get("resumen", ""),
            ]
        )
    return columnas, [[_celda_segura(valor) for valor in fila] for fila in filas]


def filas_csv(lote, chats, url_conversacion=None):
    if es_lote_qa(lote):
        return _filas_csv_qa(chats, url_conversacion, pautas.pauta_de_lote(lote))
    columnas = [
        "Conversación", "Enlace", "Agente", "Turno", "Fecha", "Estado",
        "Nota IA", "Satisfacción IA", "Resuelto",
        *[etiqueta for _, etiqueta in CRITERIOS],
        "Nota final", "Satisfacción final", "Revisor", "Comentario", "Resumen IA",
    ]
    filas = []
    for chat in chats:
        if chat.get("estado") == "descartado":
            continue
        resultado = chat.get("ia_resultado") or {}
        criterios = resultado.get("criterios") or {}
        filas.append(
            [
                chat.get("conversation_id"),
                url_conversacion(chat["conversation_id"]) if url_conversacion else "",
                chat.get("agente_nombre", ""),
                chat.get("turno") or "",
                chat.get("conversacion_fecha") or "",
                chat.get("estado", ""),
                chat.get("ia_nota") if chat.get("ia_nota") is not None else "",
                chat.get("ia_satisfaccion") or "",
                resultado.get("resuelto", ""),
                *[criterios.get(clave, "") for clave, _ in CRITERIOS],
                chat.get("nota_final") if chat.get("nota_final") is not None else "",
                chat.get("satisfaccion_final") or "",
                chat.get("revisor") or "",
                chat.get("comentario_revisor") or "",
                resultado.get("resumen", ""),
            ]
        )
    return columnas, [[_celda_segura(valor) for valor in fila] for fila in filas]
