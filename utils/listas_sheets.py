"""Listas en Sheets: links de Google Sheets que usa el equipo, con responsable y estado.

Los links se pegan a mano y se guardan en Supabase (`listas_sheets`). La identidad es el
Sheet: la dirección se reconstruye desde su ID, así nunca se guarda otra.
"""

import copy
import os
import re
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TABLA = "listas_sheets"
ESTADOS = {"pendiente": "Pendiente", "en_uso": "En uso", "terminada": "Terminada", "archivada": "Archivada"}
FILTROS_ESTADO = {"activas": "Todas menos archivadas", **ESTADOS, "todas": "Todas"}
ESTADOS_EN_CURSO = ("pendiente", "en_uso")
DIAS_OLVIDADA = 7
LIMITE_LISTADO = 1000
MAXIMOS = {"link": 2000, "nombre": 120, "responsable": 80, "nota": 500}
ETIQUETAS = {"link": "El link", "nombre": "El nombre", "responsable": "El responsable", "nota": "La nota"}

ERROR_LINK = "Pega el link de un Google Sheet (https://docs.google.com/spreadsheets/d/…)."
_RUTA_SHEET = re.compile(r"/spreadsheets/(?:u/[0-9]+/)?d/([A-Za-z0-9_-]{20,})(?:/.*)?")

try:
    ZONA = ZoneInfo("America/Caracas")
except ZoneInfoNotFoundError:
    ZONA = timezone(timedelta(hours=-4))


class ListasError(Exception):
    pass


class ListasConfigError(ListasError):
    pass


class ListaDuplicada(ListasError):
    pass


def _ahora_iso():
    return datetime.now(timezone.utc).isoformat()


def normalizar_link(texto):
    """(sheet_id, url) de un link de Google Sheets; ValueError si no lo es."""
    texto = str(texto or "").strip()
    if "://" not in texto:
        texto = "https://" + texto
    try:
        partes = urlsplit(texto)
    except ValueError as exc:
        raise ValueError(ERROR_LINK) from exc
    ruta = _RUTA_SHEET.fullmatch(partes.path)
    if partes.scheme not in ("http", "https") or partes.netloc.lower() != "docs.google.com" or not ruta:
        raise ValueError(ERROR_LINK)

    sheet_id = ruta.group(1)
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"
    query = parse_qs(partes.query)
    resourcekey = query.get("resourcekey", [""])[0]
    if re.fullmatch(r"[A-Za-z0-9_-]+", resourcekey):
        url += f"?resourcekey={resourcekey}"
    gid = (parse_qs(partes.fragment).get("gid") or query.get("gid") or [""])[0]
    if re.fullmatch(r"[0-9]+", gid):
        url += f"#gid={gid}"
    return sheet_id, url


def validar_lista(form):
    """Datos listos para guardar a partir del formulario; ValueError con el motivo."""
    campos = {nombre: str(form.get(nombre) or "").replace("\r\n", "\n").strip() for nombre in MAXIMOS}
    for nombre, maximo in MAXIMOS.items():
        if len(campos[nombre]) > maximo:
            raise ValueError(f"{ETIQUETAS[nombre]} admite hasta {maximo} caracteres.")
    sheet_id, url = normalizar_link(campos.pop("link"))
    if not campos["nombre"]:
        raise ValueError("Escribe un nombre para la lista.")
    estado = str(form.get("estado") or "").strip()
    if estado not in ESTADOS:
        raise ValueError("Elige un estado válido.")
    return {"sheet_id": sheet_id, "url": url, **campos, "estado": estado}


def _fecha(texto):
    try:
        fecha = datetime.fromisoformat(str(texto or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return fecha if fecha.tzinfo else fecha.replace(tzinfo=timezone.utc)


def esta_olvidada(fila, ahora=None):
    """Pendiente o en uso y sin cambios en la consola hace más de DIAS_OLVIDADA días."""
    fecha = _fecha(fila.get("updated_at"))
    if fecha is None or fila.get("estado") not in ESTADOS_EN_CURSO:
        return False
    return (ahora or datetime.now(timezone.utc)) - fecha > timedelta(days=DIAS_OLVIDADA)


def hace_cuanto(texto, ahora=None):
    """«hoy», «ayer» o «hace N días» según el calendario de Venezuela; "" sin fecha legible."""
    fecha = _fecha(texto)
    if fecha is None:
        return ""
    hoy = (ahora or datetime.now(timezone.utc)).astimezone(ZONA).date()
    dias = (hoy - fecha.astimezone(ZONA).date()).days
    if dias <= 0:
        return "hoy"
    return "ayer" if dias == 1 else f"hace {dias} días"


def _plano(texto):
    texto = unicodedata.normalize("NFD", str(texto or ""))
    return "".join(c for c in texto if unicodedata.category(c) != "Mn").casefold()


def filtrar(filas, estado="activas", q=""):
    if estado not in FILTROS_ESTADO:
        estado = "activas"
    palabras = _plano(q).split()

    def coincide(fila):
        if estado == "activas" and fila.get("estado") == "archivada":
            return False
        if estado in ESTADOS and fila.get("estado") != estado:
            return False
        texto = _plano(" ".join(str(fila.get(c) or "") for c in ("nombre", "responsable", "nota")))
        return all(palabra in texto for palabra in palabras)

    return [fila for fila in filas if coincide(fila)]


class SupabaseListasStore:
    def __init__(self, client):
        self.client = client

    @classmethod
    def from_env(cls):
        url = (os.getenv("SUPABASE_URL") or "").strip()
        service_role_key = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not url or not service_role_key:
            raise ListasConfigError("Configura SUPABASE_URL y SUPABASE_SERVICE_ROLE_KEY para guardar las listas.")
        try:
            from supabase import create_client
        except ImportError as exc:
            raise ListasConfigError("La dependencia 'supabase' no está instalada en el entorno.") from exc
        return cls(create_client(url, service_role_key))

    def _execute(self, query):
        try:
            response = query.execute()
        except Exception as exc:
            codigo = getattr(exc, "code", None)
            if codigo == "23505":
                raise ListaDuplicada("Ese Sheet ya está guardado.") from exc
            if codigo == "PGRST205" or "PGRST205" in str(exc) or "Could not find the table" in str(exc):
                raise ListasError(
                    "La tabla listas_sheets todavía no existe: ejecuta supabase_listas_sheets.sql en Supabase."
                ) from exc
            raise ListasError("No se pudo consultar Supabase. Inténtalo de nuevo en un momento.") from exc
        return getattr(response, "data", None) or []

    def _primera(self, query):
        data = self._execute(query)
        return data[0] if data else None

    def listar(self):
        return self._execute(
            self.client.table(TABLA).select("*").order("updated_at", desc=True).limit(LIMITE_LISTADO)
        )

    def obtener(self, id):
        return self._primera(self.client.table(TABLA).select("*").eq("id", id).limit(1))

    def por_sheet(self, sheet_id):
        return self._primera(self.client.table(TABLA).select("*").eq("sheet_id", sheet_id).limit(1))

    def crear(self, datos):
        return self._primera(self.client.table(TABLA).insert(dict(datos, updated_at=_ahora_iso())))

    def actualizar(self, id, datos):
        return self._primera(
            self.client.table(TABLA).update(dict(datos, updated_at=_ahora_iso())).eq("id", id)
        )


class MemoriaListasStore:
    """Misma interfaz en memoria, para pruebas (no guarda nada real)."""

    def __init__(self):
        self.filas = {}

    def listar(self):
        filas = sorted(self.filas.values(), key=lambda f: f["updated_at"], reverse=True)
        return copy.deepcopy(filas[:LIMITE_LISTADO])

    def obtener(self, id):
        return copy.deepcopy(self.filas.get(id))

    def por_sheet(self, sheet_id):
        return next((copy.deepcopy(f) for f in self.filas.values() if f["sheet_id"] == sheet_id), None)

    def _comprobar_duplicado(self, sheet_id, id=None):
        if any(f["sheet_id"] == sheet_id and f["id"] != id for f in self.filas.values()):
            raise ListaDuplicada("Ese Sheet ya está guardado.")

    def crear(self, datos):
        self._comprobar_duplicado(datos["sheet_id"])
        id, ahora = str(uuid.uuid4()), _ahora_iso()
        self.filas[id] = dict(datos, id=id, created_at=ahora, updated_at=ahora)
        return self.obtener(id)

    def actualizar(self, id, datos):
        if id not in self.filas:
            return None
        if "sheet_id" in datos:
            self._comprobar_duplicado(datos["sheet_id"], id)
        self.filas[id].update(datos, updated_at=_ahora_iso())
        return self.obtener(id)


def obtener_store():
    return SupabaseListasStore.from_env()
