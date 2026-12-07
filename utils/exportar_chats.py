"""Exportación de chats de Chatwoot a Markdown para auditarlos con una IA externa.

Se usa desde `scripts/exportar_chats.py` (en la PC, sin el límite de 60 s de Vercel). Escribe un archivo
por día; si el archivo ya existe ese día se salta, así una exportación cortada se retoma donde quedó.
El texto va anonimizado igual que el que recibe la IA de la herramienta y sin datos del contacto.
"""

import os
import time as reloj
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from pathlib import Path

from utils.auditoria_chats_transcripcion import construir_transcripcion_v2
from utils.chatwoot_reportes import _obtener_timezone

# Un tramo de 7 días son unas 300 páginas de 25 chats; se listan de una vez y se reparten por día.
TRAMO_DIAS = 7
MAX_PAGINAS_TRAMO = 2000
# Mensajes de varios chats a la vez: un chat tarda ~1 s en Chatwoot.
HILOS = 6
AVISO_CADA_PAGINAS = 20
# Chatwoot a veces corta la conexión con muchas peticiones seguidas: se reintenta tras estas esperas (s).
ESPERAS_REINTENTO = (5, 20, 60)
SIN_RECORTE = 10**9

ENCABEZADO = """# Chats de Chatwoot · {dia}

{cantidad} chats creados ese día{filtro}. Datos anonimizados: correos, teléfonos y números largos aparecen como
[correo], [teléfono] y [número]; no se incluyen nombres ni datos del cliente.

Cada chat trae sus datos y la conversación completa, una línea por mensaje: `[id hora] Autor: texto`.
Autores: «Cliente», «Agente (nombre)», «Nota interna (nombre)» (nota privada del agente, el cliente no la ve)
y «Sistema» (asignaciones, resoluciones y otros eventos). Los adjuntos aparecen como [imagen], [nota de voz], etc.

"""


def _fecha_local(ts, tz):
    return datetime.fromtimestamp(int(ts or 0), tz).strftime("%d/%m/%Y %H:%M")


def chat_markdown(conversacion, mensajes, tz_name, bandejas=None):
    tz = _obtener_timezone(tz_name)
    asignado = (conversacion.get("meta") or {}).get("assignee") or {}
    bandeja = (bandejas or {}).get(conversacion.get("inbox_id"), conversacion.get("inbox_id") or "")
    datos = [
        f"## Chat #{conversacion['id']}",
        "",
        f"- Agente asignado: {asignado.get('name') or 'sin asignar'}",
        f"- Fecha: {_fecha_local(conversacion.get('created_at'), tz)}",
        f"- Bandeja: {bandeja}",
        f"- Estado: {conversacion.get('status') or ''}",
        f"- Etiquetas: {', '.join(conversacion.get('labels') or []) or 'ninguna'}",
        "",
        construir_transcripcion_v2(mensajes, tz_name, max_chars=SIN_RECORTE) or "(sin mensajes)",
        "",
    ]
    return "\n".join(datos)


def _con_reintentos(funcion, *args, **kwargs):
    for espera in ESPERAS_REINTENTO:
        try:
            return funcion(*args, **kwargs)
        except Exception:  # noqa: BLE001 - corte de red o error pasajero de Chatwoot
            reloj.sleep(espera)
    return funcion(*args, **kwargs)


def conversaciones_por_dia(chatwoot, desde, hasta, tz, bandejas=None, log=print):
    """Conversaciones creadas entre `desde` y `hasta` (días locales), agrupadas por día y ordenadas por número.

    Se pide el tramo entero de una vez: Chatwoot amplía el filtro un día por lado, así que pedir día por día
    triplicaría las páginas.
    """
    since = int(datetime.combine(desde, time(0, 0, 0), tzinfo=tz).timestamp())
    until = int(datetime.combine(hasta, time(23, 59, 59), tzinfo=tz).timestamp())
    por_id, leidos = {}, 0
    for pagina in range(1, MAX_PAGINAS_TRAMO + 1):
        resultado = _con_reintentos(chatwoot.conversaciones_en_rango, since, until, page=pagina, inbox_ids=bandejas)
        if not resultado:
            break
        leidos += len(resultado)
        if pagina % AVISO_CADA_PAGINAS == 0:
            log(f"  … página {pagina}, {leidos} chats leídos")
        for conversacion in resultado:
            if conversacion.get("id") is not None and since <= int(conversacion.get("created_at") or 0) <= until:
                por_id[int(conversacion["id"])] = conversacion
    else:
        raise RuntimeError(f"el tramo tiene más de {MAX_PAGINAS_TRAMO} páginas en Chatwoot")
    dias = {}
    for cid in sorted(por_id):
        dia = datetime.fromtimestamp(int(por_id[cid]["created_at"]), tz).date()
        dias.setdefault(dia, []).append(por_id[cid])
    return dias


def _nombres_bandejas(chatwoot):
    listar = getattr(chatwoot, "listar_bandejas", None)
    if not listar:
        return {}
    return {int(b["id"]): b.get("name") or b.get("nombre") or "" for b in listar() or [] if b.get("id") is not None}


def _bloques(chatwoot, conversaciones, tz_name, nombres, hilos):
    def bloque(conversacion):
        mensajes = _con_reintentos(chatwoot.mensajes_de_conversacion, conversacion["id"])
        return chat_markdown(conversacion, mensajes, tz_name, nombres)

    with ThreadPoolExecutor(max_workers=max(1, int(hilos))) as grupo:
        return list(grupo.map(bloque, conversaciones))


def _escribir(destino, texto):
    temporal = destino.with_suffix(".md.tmp")
    temporal.write_text(texto, encoding="utf-8")
    os.replace(temporal, destino)


def exportar(chatwoot, desde, hasta, carpeta, tz_name, agentes=None, bandejas=None, hilos=HILOS, log=print):
    """Escribe `chats_AAAA-MM-DD.md` por cada día del rango.

    Devuelve días escritos, chats, días ya exportados (se saltan) y días que fallaron (quedan sin archivo para
    reintentarlos en la próxima corrida).
    """
    tz = _obtener_timezone(tz_name)
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    nombres = _nombres_bandejas(chatwoot)
    agentes = {int(a) for a in agentes} if agentes else None
    filtro = " (solo los agentes elegidos)" if agentes else ""
    resultado = {"dias": 0, "chats": 0, "omitidos": 0, "fallidos": []}

    inicio = desde
    while inicio <= hasta:
        fin = min(hasta, inicio + timedelta(days=TRAMO_DIAS - 1))
        dias = [inicio + timedelta(days=i) for i in range((fin - inicio).days + 1)]
        pendientes = [d for d in dias if not (carpeta / f"chats_{d.isoformat()}.md").exists()]
        resultado["omitidos"] += len(dias) - len(pendientes)
        if pendientes:
            log(f"Listando chats del {pendientes[0]} al {pendientes[-1]} (puede tardar unos minutos)…")
            try:
                por_dia = conversaciones_por_dia(chatwoot, pendientes[0], pendientes[-1], tz, bandejas, log)
            except Exception as exc:  # noqa: BLE001 - los días quedan sin archivo y se reintentan
                resultado["fallidos"].extend(d.isoformat() for d in pendientes)
                log(f"No se pudieron listar los chats ({exc}); esos días quedan pendientes.")
                por_dia = None
            for dia in pendientes if por_dia is not None else []:
                conversaciones = por_dia.get(dia, [])
                if agentes is not None:
                    conversaciones = [
                        c for c in conversaciones if ((c.get("meta") or {}).get("assignee") or {}).get("id") in agentes
                    ]
                try:
                    bloques = _bloques(chatwoot, conversaciones, tz_name, nombres, hilos)
                except Exception as exc:  # noqa: BLE001 - el día queda sin archivo y se reintenta
                    resultado["fallidos"].append(dia.isoformat())
                    log(f"{dia}: falló ({exc}); queda pendiente para la próxima corrida.")
                    continue
                encabezado = ENCABEZADO.format(dia=dia.strftime("%d/%m/%Y"), cantidad=len(bloques), filtro=filtro)
                _escribir(carpeta / f"chats_{dia.isoformat()}.md", encabezado + "\n".join(bloques))
                resultado["dias"] += 1
                resultado["chats"] += len(bloques)
                log(f"{dia}: {len(bloques)} chats")
        inicio = fin + timedelta(days=1)
    return resultado
