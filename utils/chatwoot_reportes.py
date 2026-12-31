import csv
import html
import io
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
import requests


class ChatwootConfigError(ValueError):
    pass


@dataclass
class RangoChatwoot:
    fecha: date
    since: int
    until: int
    timezone: str
    inicio_local: str
    fin_local: str


@dataclass
class RangoReporteChatwoot:
    rangos: list
    fecha: date
    fecha_fin: date
    timezone: str
    inicio_local: str
    fin_local: str


MEDIA_NOCHE_HORA_INICIO = "21:00"
MEDIA_NOCHE_HORA_FIN_CORTA = "05:30"
MEDIA_NOCHE_HORA_FIN_DEFAULT = "06:30"
HORARIOS_TURNOS_CHATWOOT = {
    "Mañana": ("04:00", "12:30"),
    "Tarde": ("12:00", "21:30"),
    "Noche": ("21:00", MEDIA_NOCHE_HORA_FIN_DEFAULT),
}


def _env_requerida(nombre):
    valor = os.getenv(nombre, "").strip()
    if not valor:
        raise ChatwootConfigError(f"Falta configurar {nombre}.")
    return valor


def _base_url():
    return os.getenv("CHATWOOT_BASE_URL", "https://app.chatwoot.com").strip().rstrip("/")


def _account_id():
    return _env_requerida("CHATWOOT_ACCOUNT_ID")


def _api_token():
    return _env_requerida("CHATWOOT_API_ACCESS_TOKEN")


def _timezone():
    return os.getenv("CHATWOOT_TIMEZONE", "America/Caracas").strip() or "America/Caracas"


def _timezone_venezuela():
    return "America/Caracas"


def _obtener_timezone(tz_name):
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        if tz_name == "America/Caracas":
            return timezone(timedelta(hours=-4), name=tz_name)
        if tz_name.upper() == "UTC":
            return timezone.utc
        raise ChatwootConfigError(
            f"No se pudo cargar la zona horaria {tz_name}. Usa UTC, America/Caracas "
            "o instala tzdata en el entorno."
        ) from exc


def _parsear_hora(hora_texto, nombre_campo):
    texto = str(hora_texto or "").strip()
    if not texto:
        return None
    try:
        return datetime.strptime(texto, "%H:%M").time()
    except ValueError as exc:
        raise ValueError(f"{nombre_campo} debe tener formato HH:MM.") from exc


def resolver_fechas_periodo(periodo_fechas=None, fecha_inicio_texto=None, fecha_fin_texto=None):
    periodo = str(periodo_fechas or "").strip().lower()
    if not periodo:
        return fecha_inicio_texto, fecha_fin_texto

    tz = _obtener_timezone(_timezone_venezuela())
    hoy = datetime.now(tz).date()

    if periodo == "hoy":
        fecha = hoy.isoformat()
        return fecha, fecha
    if periodo == "ayer":
        fecha = (hoy - timedelta(days=1)).isoformat()
        return fecha, fecha
    if periodo == "rango":
        return fecha_inicio_texto, fecha_fin_texto

    raise ValueError("Periodo de fechas invalido. Usa hoy, ayer o rango.")


def construir_rango_chatwoot(fecha_texto=None, hora_inicio_texto=None, hora_fin_texto=None):
    tz_name = _timezone_venezuela()
    tz = _obtener_timezone(tz_name)
    ahora = datetime.now(tz)

    if fecha_texto:
        fecha = datetime.strptime(fecha_texto, "%Y-%m-%d").date()
    else:
        fecha = ahora.date()

    hora_inicio = _parsear_hora(hora_inicio_texto, "La hora de inicio") or time.min
    hora_fin = _parsear_hora(hora_fin_texto, "La hora de fin")

    inicio = datetime.combine(fecha, hora_inicio, tzinfo=tz)
    if hora_fin:
        fin = datetime.combine(fecha, hora_fin, tzinfo=tz) + timedelta(seconds=59)
    elif fecha == ahora.date():
        fin = ahora
    else:
        fin = datetime.combine(fecha + timedelta(days=1), time.min, tzinfo=tz) - timedelta(seconds=1)

    if fin <= inicio:
        raise ValueError("La hora de fin debe ser posterior a la hora de inicio.")

    return RangoChatwoot(
        fecha=fecha,
        since=int(inicio.timestamp()),
        until=int(fin.timestamp()),
        timezone=tz_name,
        inicio_local=inicio.strftime("%Y-%m-%d %H:%M:%S"),
        fin_local=fin.strftime("%Y-%m-%d %H:%M:%S"),
    )


def construir_rango_chatwoot_fechas(
    fecha_inicio_texto=None,
    fecha_fin_texto=None,
    hora_inicio_texto=None,
    hora_fin_texto=None,
):
    tz_name = _timezone_venezuela()
    tz = _obtener_timezone(tz_name)
    ahora = datetime.now(tz)

    if fecha_inicio_texto:
        fecha_inicio = datetime.strptime(fecha_inicio_texto, "%Y-%m-%d").date()
    else:
        fecha_inicio = ahora.date()

    if fecha_fin_texto:
        fecha_fin = datetime.strptime(fecha_fin_texto, "%Y-%m-%d").date()
    else:
        fecha_fin = fecha_inicio

    if fecha_fin < fecha_inicio:
        raise ValueError("La fecha fin debe ser igual o posterior a la fecha inicio.")

    hora_inicio = _parsear_hora(hora_inicio_texto, "La hora de inicio") or time.min
    hora_fin = _parsear_hora(hora_fin_texto, "La hora de fin")

    inicio = datetime.combine(fecha_inicio, hora_inicio, tzinfo=tz)
    if hora_fin:
        fin = datetime.combine(fecha_fin, hora_fin, tzinfo=tz) + timedelta(seconds=59)
    elif fecha_fin == ahora.date():
        fin = ahora
    else:
        fin = datetime.combine(fecha_fin + timedelta(days=1), time.min, tzinfo=tz) - timedelta(seconds=1)

    if fin <= inicio:
        raise ValueError("El fin del rango debe ser posterior al inicio.")

    return RangoChatwoot(
        fecha=fecha_inicio,
        since=int(inicio.timestamp()),
        until=int(fin.timestamp()),
        timezone=tz_name,
        inicio_local=inicio.strftime("%Y-%m-%d %H:%M:%S"),
        fin_local=fin.strftime("%Y-%m-%d %H:%M:%S"),
    )


def construir_rango_diario(fecha_texto=None):
    return construir_rango_chatwoot(fecha_texto)


def construir_rango_media_noche(fecha_texto=None, hora_fin_texto=None):
    tz_name = _timezone_venezuela()
    tz = _obtener_timezone(tz_name)
    ahora = datetime.now(tz)

    if fecha_texto:
        fecha = datetime.strptime(fecha_texto, "%Y-%m-%d").date()
    else:
        fecha = ahora.date()

    hora_fin_texto = hora_fin_texto or MEDIA_NOCHE_HORA_FIN_DEFAULT
    hora_fin = _parsear_hora(hora_fin_texto, "La hora de fin de media noche")
    if hora_fin_texto not in {MEDIA_NOCHE_HORA_FIN_CORTA, MEDIA_NOCHE_HORA_FIN_DEFAULT}:
        raise ValueError("El fin del turno Noche debe ser 05:30 o 06:30.")

    inicio = datetime.combine(fecha - timedelta(days=1), time(21, 0), tzinfo=tz)
    fin_programado = datetime.combine(fecha, hora_fin, tzinfo=tz) + timedelta(seconds=59)
    fin = min(ahora, fin_programado) if fecha == ahora.date() and ahora < fin_programado else fin_programado

    if fin <= inicio:
        raise ValueError("El fin del rango debe ser posterior al inicio.")

    return RangoChatwoot(
        fecha=fecha,
        since=int(inicio.timestamp()),
        until=int(fin.timestamp()),
        timezone=tz_name,
        inicio_local=inicio.strftime("%Y-%m-%d %H:%M:%S"),
        fin_local=fin.strftime("%Y-%m-%d %H:%M:%S"),
    )


def _rango_desde_datetimes(fecha, inicio, fin, tz_name):
    if fin <= inicio:
        return None
    return RangoChatwoot(
        fecha=fecha,
        since=int(inicio.timestamp()),
        until=int(fin.timestamp()),
        timezone=tz_name,
        inicio_local=inicio.strftime("%Y-%m-%d %H:%M:%S"),
        fin_local=fin.strftime("%Y-%m-%d %H:%M:%S"),
    )


def _limitar_rango_al_momento(inicio, fin, ahora):
    if inicio > ahora:
        return None
    if fin > ahora:
        fin = ahora
    return inicio, fin


def construir_rangos_turno_chatwoot(fecha, turno, hora_fin_media_noche=None):
    tz_name = _timezone_venezuela()
    tz = _obtener_timezone(tz_name)
    ahora = datetime.now(tz)

    if turno == "Noche":
        hora_fin_texto = hora_fin_media_noche or MEDIA_NOCHE_HORA_FIN_DEFAULT
        if hora_fin_texto not in {MEDIA_NOCHE_HORA_FIN_CORTA, MEDIA_NOCHE_HORA_FIN_DEFAULT}:
            raise ValueError("El fin del turno Noche debe ser 05:30 o 06:30.")
        hora_fin = _parsear_hora(hora_fin_texto, "La hora de fin de media noche")
        segmentos = [
            (
                datetime.combine(fecha - timedelta(days=1), time(21, 0), tzinfo=tz),
                datetime.combine(fecha, time.min, tzinfo=tz) - timedelta(seconds=1),
            ),
            (
                datetime.combine(fecha, time.min, tzinfo=tz),
                datetime.combine(fecha, hora_fin, tzinfo=tz) + timedelta(seconds=59),
            ),
        ]
    elif turno in HORARIOS_TURNOS_CHATWOOT:
        hora_inicio_texto, hora_fin_texto = HORARIOS_TURNOS_CHATWOOT[turno]
        hora_inicio = _parsear_hora(hora_inicio_texto, f"La hora de inicio de {turno}")
        hora_fin = _parsear_hora(hora_fin_texto, f"La hora de fin de {turno}")
        segmentos = [
            (
                datetime.combine(fecha, hora_inicio, tzinfo=tz),
                datetime.combine(fecha, hora_fin, tzinfo=tz) + timedelta(seconds=59),
            )
        ]
    else:
        segmentos = [
            (
                datetime.combine(fecha, time.min, tzinfo=tz),
                datetime.combine(fecha + timedelta(days=1), time.min, tzinfo=tz) - timedelta(seconds=1),
            )
        ]

    rangos = []
    for inicio, fin in segmentos:
        limitado = _limitar_rango_al_momento(inicio, fin, ahora)
        if not limitado:
            continue
        inicio_limitado, fin_limitado = limitado
        rango = _rango_desde_datetimes(fecha, inicio_limitado, fin_limitado, tz_name)
        if rango:
            rangos.append(rango)
    return rangos


def construir_consultas_turnos_chatwoot(
    fecha_inicio_texto=None,
    fecha_fin_texto=None,
    turnos_config=None,
    tipo_rango="diario",
    hora_fin_media_noche=None,
):
    tz_name = _timezone_venezuela()
    tz = _obtener_timezone(tz_name)
    ahora = datetime.now(tz)

    if fecha_inicio_texto:
        fecha_inicio = datetime.strptime(fecha_inicio_texto, "%Y-%m-%d").date()
    else:
        fecha_inicio = ahora.date()

    if fecha_fin_texto:
        fecha_fin = datetime.strptime(fecha_fin_texto, "%Y-%m-%d").date()
    else:
        fecha_fin = fecha_inicio

    if fecha_fin < fecha_inicio:
        raise ValueError("La fecha fin debe ser igual o posterior a la fecha inicio.")

    # El reporte diario siempre representa el periodo seleccionado completo.
    # Los turnos solo se usan despues para organizar los agentes, no para
    # recortar sus estadisticas a una ventana distinta.
    if tipo_rango != "media_noche":
        rango = construir_rango_chatwoot_fechas(fecha_inicio.isoformat(), fecha_fin.isoformat())
        return [{"turno": None, "rango": rango}]

    turnos = ["Noche"]

    consultas = []
    for fecha in _fechas_inclusivas(fecha_inicio, fecha_fin):
        for turno in turnos:
            if turno == "Sin asignar":
                continue
            rangos = construir_rangos_turno_chatwoot(fecha, turno, hora_fin_media_noche)
            for rango in rangos:
                consultas.append({"turno": turno, "rango": rango})

    if not consultas:
        raise ValueError("No hay rangos de Chatwoot para consultar en el periodo seleccionado.")

    return consultas


def _fechas_inclusivas(fecha_inicio, fecha_fin):
    fecha = fecha_inicio
    while fecha <= fecha_fin:
        yield fecha
        fecha += timedelta(days=1)


def construir_rangos_media_noche(fecha_inicio_texto=None, fecha_fin_texto=None, hora_fin_texto=None):
    tz_name = _timezone_venezuela()
    tz = _obtener_timezone(tz_name)
    ahora = datetime.now(tz)

    if fecha_inicio_texto:
        fecha_inicio = datetime.strptime(fecha_inicio_texto, "%Y-%m-%d").date()
    else:
        fecha_inicio = ahora.date()

    if fecha_fin_texto:
        fecha_fin = datetime.strptime(fecha_fin_texto, "%Y-%m-%d").date()
    else:
        fecha_fin = fecha_inicio

    if fecha_fin < fecha_inicio:
        raise ValueError("La fecha fin debe ser igual o posterior a la fecha inicio.")

    return [
        construir_rango_media_noche(fecha.isoformat(), hora_fin_texto)
        for fecha in _fechas_inclusivas(fecha_inicio, fecha_fin)
    ]


def construir_rango_reporte(
    tipo_rango="diario",
    fecha_texto=None,
    hora_inicio_texto=None,
    hora_fin_texto=None,
    fecha_fin_texto=None,
):
    if tipo_rango == "media_noche":
        rangos = construir_rangos_media_noche(fecha_texto, fecha_fin_texto, hora_fin_texto)
    else:
        rangos = [
            construir_rango_chatwoot_fechas(
                fecha_texto,
                fecha_fin_texto,
                hora_inicio_texto,
                hora_fin_texto,
            )
        ]

    return RangoReporteChatwoot(
        rangos=rangos,
        fecha=rangos[0].fecha,
        fecha_fin=rangos[-1].fecha,
        timezone=rangos[0].timezone,
        inicio_local=rangos[0].inicio_local,
        fin_local=rangos[-1].fin_local,
    )


def _rango_unico_reporte(
    tipo_rango="diario",
    fecha_texto=None,
    hora_inicio_texto=None,
    hora_fin_texto=None,
):
    return construir_rango_reporte(tipo_rango, fecha_texto, hora_inicio_texto, hora_fin_texto).rangos[0]


class ChatwootClient:
    def __init__(self, base_url=None, account_id=None, api_token=None, timeout=30):
        self.base_url = (base_url or _base_url()).rstrip("/")
        self.account_id = account_id or _account_id()
        self.api_token = api_token or _api_token()
        self.timeout = timeout

    @property
    def headers(self):
        return {"api_access_token": self.api_token}

    def get(self, path, params=None):
        url = f"{self.base_url}{path}"
        respuesta = requests.get(url, headers=self.headers, params=params or {}, timeout=self.timeout)
        if respuesta.status_code >= 400:
            self._raise_http_error(respuesta, url)
        try:
            return respuesta.json()
        except ValueError as exc:
            content_type = respuesta.headers.get("content-type", "")
            raise RuntimeError(
                "Chatwoot no devolvio JSON. "
                f"URL: {url}. Content-Type: {content_type}."
            ) from exc

    def post(self, path, json, params=None):
        url = f"{self.base_url}{path}"
        respuesta = requests.post(url, headers=self.headers, json=json, params=params or {}, timeout=self.timeout)
        if respuesta.status_code >= 400:
            self._raise_http_error(respuesta, url)
        try:
            return respuesta.json()
        except ValueError as exc:
            raise RuntimeError(f"Chatwoot no devolvio JSON. URL: {url}.") from exc

    def listar_bandejas(self):
        return _normalizar_lista_respuesta(self.get(f"/api/v1/accounts/{self.account_id}/inboxes"))

    def conversaciones_de_agente(self, agente_id, since, until, page=1, inbox_ids=None):
        """Página cruda del filtro de Chatwoot, ampliada un día por cada lado.

        El filtro de fechas de Chatwoot es estricto y compara por día en UTC, así que
        se pide de más y el recorte exacto por epoch lo hace quien llama.
        """
        tz = _obtener_timezone(_timezone())
        desde = datetime.fromtimestamp(int(since), tz).date() - timedelta(days=1)
        hasta = datetime.fromtimestamp(int(until), tz).date() + timedelta(days=2)
        filtros = [
            {"attribute_key": "assignee_id", "filter_operator": "equal_to", "values": [int(agente_id)]},
            {"attribute_key": "created_at", "filter_operator": "is_greater_than", "values": [desde.isoformat()]},
            {"attribute_key": "created_at", "filter_operator": "is_less_than", "values": [hasta.isoformat()]},
        ]
        if inbox_ids:
            filtros.append(
                {"attribute_key": "inbox_id", "filter_operator": "equal_to", "values": [int(i) for i in inbox_ids]}
            )
        # Chatwoot une los filtros con el query_operator de cada uno, salvo el último.
        for filtro in filtros[:-1]:
            filtro["query_operator"] = "and"
        payload = {"payload": filtros}
        respuesta = self.post(
            f"/api/v1/accounts/{self.account_id}/conversations/filter",
            json=payload,
            params={"page": int(page)},
        )
        conversaciones = _normalizar_lista_respuesta(respuesta)
        if not conversaciones and isinstance(respuesta, dict) and isinstance(respuesta.get("data"), dict):
            conversaciones = _normalizar_lista_respuesta(respuesta["data"])
        return conversaciones

    def conversaciones_en_rango(self, since, until, page=1, inbox_ids=None):
        """Página cruda del filtro de Chatwoot para todas las conversaciones del rango, sin filtrar por agente.

        Igual que `conversaciones_de_agente`: se amplía un día por lado y el recorte exacto lo hace quien llama.
        """
        tz = _obtener_timezone(_timezone())
        desde = datetime.fromtimestamp(int(since), tz).date() - timedelta(days=1)
        hasta = datetime.fromtimestamp(int(until), tz).date() + timedelta(days=2)
        filtros = [
            {"attribute_key": "created_at", "filter_operator": "is_greater_than", "values": [desde.isoformat()]},
            {"attribute_key": "created_at", "filter_operator": "is_less_than", "values": [hasta.isoformat()]},
        ]
        if inbox_ids:
            filtros.append(
                {"attribute_key": "inbox_id", "filter_operator": "equal_to", "values": [int(i) for i in inbox_ids]}
            )
        for filtro in filtros[:-1]:
            filtro["query_operator"] = "and"
        respuesta = self.post(
            f"/api/v1/accounts/{self.account_id}/conversations/filter",
            json={"payload": filtros},
            params={"page": int(page)},
        )
        conversaciones = _normalizar_lista_respuesta(respuesta)
        if not conversaciones and isinstance(respuesta, dict) and isinstance(respuesta.get("data"), dict):
            conversaciones = _normalizar_lista_respuesta(respuesta["data"])
        return conversaciones

    def mensajes_de_conversacion(self, conversation_id, max_paginas=5):
        mensajes = {}
        params = {}
        for _ in range(max_paginas):
            pagina = _normalizar_lista_respuesta(
                self.get(
                    f"/api/v1/accounts/{self.account_id}/conversations/{int(conversation_id)}/messages",
                    params=dict(params),
                )
            )
            if not pagina:
                break
            for mensaje in pagina:
                if mensaje.get("id") is not None:
                    mensajes[mensaje["id"]] = mensaje
            params = {"before": min(m["id"] for m in pagina if m.get("id") is not None)}
        return sorted(mensajes.values(), key=lambda m: (m.get("created_at") or 0, m.get("id") or 0))

    def conversacion(self, conversation_id):
        """Detalle de una conversación: agente asignado (`meta.assignee`), bandeja y fecha de creación."""
        return self.get(f"/api/v1/accounts/{self.account_id}/conversations/{int(conversation_id)}")

    def url_conversacion(self, conversation_id):
        return f"{self.base_url}/app/accounts/{self.account_id}/conversations/{int(conversation_id)}"

    def _raise_http_error(self, respuesta, url):
        detalle = respuesta.text[:300]
        content_type = respuesta.headers.get("content-type", "")
        if "<!DOCTYPE html" in detalle or "text/html" in content_type:
            raise RuntimeError(
                f"Chatwoot respondio {respuesta.status_code} con una pagina HTML en {url}. "
                "Verifica que CHATWOOT_BASE_URL apunte a https://chat.mybrandpatch.com, "
                "CHATWOOT_ACCOUNT_ID sea 2 y que el endpoint custom de llamadas exista."
            )
        raise RuntimeError(f"Chatwoot respondio {respuesta.status_code} en {url}: {detalle}")

    def listar_agentes(self):
        return self.get(f"/api/v1/accounts/{self.account_id}/agents")

    def respuestas_csat(self, since, until, max_paginas=40):
        respuestas = []
        vistos = set()
        for pagina in range(1, max_paginas + 1):
            lote = _normalizar_lista_respuesta(
                self.get(
                    f"/api/v1/accounts/{self.account_id}/csat_survey_responses",
                    params={"since": str(since), "until": str(until), "page": pagina},
                )
            )
            if not lote:
                break
            for item in lote:
                item_id = item.get("id")
                if item_id is not None:
                    if item_id in vistos:
                        continue
                    vistos.add(item_id)
                respuestas.append(item)
        return respuestas

    def metricas_csat(self, since, until):
        return self.get(
            f"/api/v1/accounts/{self.account_id}/csat_survey_responses/metrics",
            params={"since": str(since), "until": str(until)},
        )

    def resumen_por_agente(self, rango):
        return self.get(
            f"/api/v2/accounts/{self.account_id}/summary_reports/agent",
            params={"since": str(rango.since), "until": str(rango.until)},
        )

    def metricas_sla(self, rango, agente_id=None):
        params = {"since": str(rango.since), "until": str(rango.until)}
        if agente_id is not None:
            params["assigned_agent_id"] = str(agente_id)
        return self.get(f"/api/v1/accounts/{self.account_id}/applied_slas/metrics", params=params)

    def sla_incumplidos(self, rango):
        """Chats con SLA incumplido. Usa la descarga CSV porque trae todos: la lista paginada no tiene un
        orden fijo y repite y omite filas."""
        url = f"{self.base_url}/api/v1/accounts/{self.account_id}/applied_slas/download"
        params = {"since": str(rango.since), "until": str(rango.until)}
        respuesta = requests.get(url, headers=self.headers, params=params, timeout=self.timeout)
        if respuesta.status_code >= 400:
            self._raise_http_error(respuesta, url)
        # Chatwoot escapa el CSV como HTML (&quot;) y deja líneas en blanco.
        texto = html.unescape(respuesta.content.decode("utf-8-sig"))
        filas = [fila for fila in csv.reader(io.StringIO(texto)) if fila]
        # Columnas: chat, política, agente, equipo, bandeja, etiquetas, enlace, eventos.
        if not filas or any(len(fila) != 8 for fila in filas):
            raise RuntimeError("Chatwoot cambió el formato de la descarga de SLA.")
        return [
            {
                "conversacion": int(fila[0]),
                "agente": fila[2].strip(),
                "bandeja": fila[4].strip(),
                "eventos": {evento.strip() for evento in fila[7].split(",")},
            }
            for fila in filas[1:]
        ]

    def mensajes_salientes_por_agente(self, rango):
        return self.get(
            f"/api/v2/accounts/{self.account_id}/reports/outgoing_messages_count",
            params={"group_by": "agent", "since": str(rango.since), "until": str(rango.until)},
        )

    def estadisticas_llamadas(self, rango, group_by="agent"):
        return self.get(
            f"/custom/api/v1/accounts/{self.account_id}/call_stats",
            params={"group_by": group_by, "since": str(rango.since), "until": str(rango.until)},
        )


def _partir_nombre(nombre):
    partes = str(nombre or "").strip().split()
    if not partes:
        return "", ""
    return partes[0], " ".join(partes[1:])


def _indice_agentes(agentes):
    indice = {}
    for agente in agentes or []:
        agente_id = agente.get("id")
        if agente_id is None:
            continue
        nombre = agente.get("name") or agente.get("available_name") or agente.get("email") or f"Agente {agente_id}"
        indice[int(agente_id)] = nombre
    return indice


def _normalizar_lista_respuesta(respuesta):
    if isinstance(respuesta, list):
        return respuesta
    if isinstance(respuesta, dict):
        payload = respuesta.get("payload")
        if isinstance(payload, list):
            return payload
        data = respuesta.get("data")
        if isinstance(data, list):
            return data
    return []


def _normalizar_float(valor):
    numero = pd.to_numeric(valor, errors="coerce")
    if pd.isna(numero):
        return 0.0
    return float(numero)


def _normalizar_int(valor):
    return int(round(_normalizar_float(valor)))


def _valor(item, *claves, default=None):
    for clave in claves:
        if clave in item:
            return item.get(clave)
    return default


def _filas_call_stats(respuesta):
    if isinstance(respuesta, dict):
        filas = respuesta.get("rows")
        if isinstance(filas, list):
            return filas
    if isinstance(respuesta, list):
        return respuesta
    return []


def _nombre_fila_call_stats(fila, agentes):
    agente_id = _valor(fila, "id", "agent_id", "agentId")
    if agente_id is not None:
        try:
            agente_id = int(agente_id)
        except (TypeError, ValueError):
            pass
        nombre = agentes.get(agente_id)
        if nombre:
            return nombre

    return (
        _valor(fila, "name")
        or _valor(fila, "agent")
        or _valor(fila, "email")
        or _valor(fila, "inbox")
        or "Sin asignar"
    )


def _dataframe_desde_call_stats(respuesta, agentes):
    filas = []
    for item in _filas_call_stats(respuesta):
        nombre = _nombre_fila_call_stats(item, agentes)
        first_name, last_name = _partir_nombre(nombre)

        contestadas = _normalizar_int(_valor(item, "callsAnswered", "calls_answered"))
        perdidas = _normalizar_int(
            _valor(
                item,
                "missedCalls",
                "missed_calls",
                "callsMissed",
                "calls_missed",
                "missed",
                "missedCount",
                "missed_count",
                "unattendedCalls",
                "unattended_calls",
            )
        )
        salientes = _normalizar_int(_valor(item, "outboundCalls", "outbound_calls"))
        mins_llamadas = _normalizar_float(_valor(item, "callMinutes", "call_minutes"))
        mins_salientes = _normalizar_float(
            _valor(item, "outboundCallMinutes", "outbound_call_minutes")
        )

        if not any([contestadas, perdidas, salientes, mins_llamadas, mins_salientes]):
            continue

        filas.append(
            {
                "First Name": first_name,
                "Last Name": last_name,
                "Calls": contestadas,
                "Outgoing calls": salientes,
                "Missed calls": perdidas,
                "Call seconds": round(mins_llamadas * 60),
                "Outgoing call seconds": round(mins_salientes * 60),
                "Worktime": "00:00:01",
            }
        )

    return pd.DataFrame(filas)


def _filtrar_dataframe_por_turno(df, turno, turnos_config):
    if df.empty:
        return df

    from utils.turnos import obtener_turno

    df = df.copy()
    agentes = (df["First Name"].fillna("") + " " + df["Last Name"].fillna("")).str.strip()
    return df[agentes.apply(lambda nombre: obtener_turno(nombre, turnos_config) == turno)].copy()


def obtener_dataframe_reporte_chatwoot(
    fecha_texto=None,
    hora_inicio_texto=None,
    hora_fin_texto=None,
    cliente=None,
    tipo_rango="diario",
    fecha_fin_texto=None,
    periodo_fechas=None,
    turnos_config=None,
):
    fecha_texto, fecha_fin_texto = resolver_fechas_periodo(periodo_fechas, fecha_texto, fecha_fin_texto)
    if turnos_config is None:
        from utils.turnos import cargar_turnos_fijos

        turnos_config = cargar_turnos_fijos()

    consultas_turnos = construir_consultas_turnos_chatwoot(
        fecha_texto,
        fecha_fin_texto,
        turnos_config=turnos_config,
        tipo_rango=tipo_rango,
        hora_fin_media_noche=hora_fin_texto,
    )
    cliente = cliente or ChatwootClient()

    agentes = _indice_agentes(_normalizar_lista_respuesta(cliente.listar_agentes()))
    dataframes = []
    for consulta in consultas_turnos:
        rango = consulta["rango"]
        turno = consulta["turno"]
        respuesta_call_stats = cliente.estadisticas_llamadas(rango, group_by="agent")
        df_turno = _dataframe_desde_call_stats(respuesta_call_stats, agentes)
        if turno:
            df_turno = _filtrar_dataframe_por_turno(df_turno, turno, turnos_config)
        dataframes.append(df_turno)

    df = pd.concat(dataframes, ignore_index=True) if dataframes else pd.DataFrame()
    if df.empty:
        df = pd.DataFrame(
            columns=[
                "First Name",
                "Last Name",
                "Calls",
                "Outgoing calls",
                "Missed calls",
                "Call seconds",
                "Outgoing call seconds",
                "Worktime",
            ]
        )

    primer_rango = min((consulta["rango"] for consulta in consultas_turnos), key=lambda rango: rango.since)
    ultimo_rango = max((consulta["rango"] for consulta in consultas_turnos), key=lambda rango: rango.until)

    metadata = {
        "fecha": primer_rango.fecha.isoformat(),
        "fecha_fin": ultimo_rango.fecha.isoformat(),
        "since": primer_rango.since,
        "until": ultimo_rango.until,
        "timezone": primer_rango.timezone,
        "inicio_local": primer_rango.inicio_local,
        "fin_local": ultimo_rango.fin_local,
        "fuente": "Chatwoot",
        "tipo_rango": tipo_rango,
        "periodo_fechas": periodo_fechas or "personalizado",
        "cantidad_rangos": len(consultas_turnos),
        "modo_consulta": "ventanas_media_noche" if tipo_rango == "media_noche" else "periodo_completo",
        "detalle_rangos": [
            {
                "turno": consulta["turno"] or "Todos los turnos",
                "inicio_local": consulta["rango"].inicio_local,
                "fin_local": consulta["rango"].fin_local,
            }
            for consulta in consultas_turnos
        ],
    }
    return df, metadata
