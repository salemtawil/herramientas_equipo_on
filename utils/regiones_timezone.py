"""Regiones de Amazon Flex aprendidas: zona horaria de las que no están en la lista fija.

Flujo: la lista fija del código resuelve casi todo. Las regiones que quedan "Sin asignar"
se buscan en Supabase (`regiones_timezone`) y, si tampoco están, se le preguntan a la IA
en una sola consulta. Lo que responde la IA se guarda como pendiente de revisión, así la
próxima vez no se vuelve a consultar. Cualquier fallo (sin Supabase, sin IA, límite de la
IA) deja la región "Sin asignar" sin romper la herramienta.
"""

import copy
import logging
import os
import re
import unicodedata
from datetime import datetime, timezone

from utils import ia_chat

logger = logging.getLogger(__name__)

TABLA = "regiones_timezone"
TZ_VALIDAS = ("ET", "CT", "MT", "AZ", "PT", "AKT", "HT")
TZ_DESCONOCIDA = "desconocida"
SIN_ASIGNAR = "Sin asignar"
# Tope por análisis para no pasar el límite de tiempo de Vercel.
MAX_REGIONES_IA = 80
TAMANO_LOTE_IA = 40
TIMEOUT_IA = 40

PATRON_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class RegionesError(Exception):
    pass


class RegionesConfigError(RegionesError):
    pass


def _ahora_iso():
    return datetime.now(timezone.utc).isoformat()


def clave_region(region):
    texto = unicodedata.normalize("NFD", str(region or "").strip())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"\s+", " ", texto).strip()


def parece_nombre_de_region(region):
    """Descarta IDs y números: Amazon Flex a veces exporta la región como UUID o número."""
    clave = clave_region(region)
    if not clave or PATRON_UUID.match(clave):
        return False
    return len(re.findall(r"[a-z]", clave)) >= 3


class SupabaseRegionesStore:
    def __init__(self, client):
        self.client = client

    @classmethod
    def from_env(cls):
        url = (os.getenv("SUPABASE_URL") or "").strip()
        service_role_key = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not url or not service_role_key:
            raise RegionesConfigError(
                "Configura SUPABASE_URL y SUPABASE_SERVICE_ROLE_KEY para guardar las regiones aprendidas."
            )
        try:
            from supabase import create_client
        except ImportError as exc:
            raise RegionesConfigError("La dependencia 'supabase' no está instalada en el entorno.") from exc
        return cls(create_client(url, service_role_key))

    def _execute(self, query):
        try:
            response = query.execute()
        except Exception as exc:
            if "PGRST205" in str(exc) or "Could not find the table" in str(exc):
                raise RegionesError("La tabla regiones_timezone todavía no existe en Supabase.") from exc
            raise RegionesError(
                f"No se pudo consultar Supabase: {exc}. Verifica que exista la tabla de supabase_regiones_timezone.sql."
            ) from exc
        return getattr(response, "data", None) or []

    def buscar(self, claves):
        filas = {}
        claves = list(claves)
        for desde in range(0, len(claves), 200):
            for fila in self._execute(
                self.client.table(TABLA).select("*").in_("region", claves[desde : desde + 200])
            ):
                filas[fila["region"]] = fila
        return filas

    def guardar_nuevas(self, filas):
        """Inserta regiones que no existían; nunca pisa una ya guardada (p. ej. corregida a mano)."""
        if not filas:
            return
        ahora = _ahora_iso()
        self._execute(
            self.client.table(TABLA).upsert(
                [dict(f, updated_at=ahora) for f in filas], on_conflict="region", ignore_duplicates=True
            )
        )

    def listar(self):
        return self._execute(
            self.client.table(TABLA).select("*").order("revisada").order("updated_at", desc=True).limit(1000)
        )

    def actualizar(self, region, tz, revisada=True):
        data = self._execute(
            self.client.table(TABLA)
            .update({"tz": tz, "revisada": bool(revisada), "origen": "manual", "updated_at": _ahora_iso()})
            .eq("region", region)
        )
        return data[0] if data else None


class MemoriaRegionesStore:
    """Misma interfaz en memoria, para pruebas (no guarda nada real)."""

    def __init__(self):
        self.filas = {}

    def buscar(self, claves):
        return {c: copy.deepcopy(self.filas[c]) for c in claves if c in self.filas}

    def guardar_nuevas(self, filas):
        ahora = _ahora_iso()
        for fila in filas:
            self.filas.setdefault(fila["region"], dict(fila, created_at=ahora, updated_at=ahora))

    def listar(self):
        return sorted(
            copy.deepcopy(list(self.filas.values())), key=lambda f: (f["revisada"], f["region"])
        )

    def actualizar(self, region, tz, revisada=True):
        if region not in self.filas:
            return None
        self.filas[region].update(tz=tz, revisada=bool(revisada), origen="manual", updated_at=_ahora_iso())
        return copy.deepcopy(self.filas[region])


def obtener_store():
    return SupabaseRegionesStore.from_env()


def _mensajes_ia(regiones):
    lista = "\n".join(f"- {r}" for r in regiones)
    return [
        {
            "role": "system",
            "content": (
                "Eres experto en geografía de Estados Unidos y Canadá. Recibes nombres de regiones de entrega "
                "de Amazon Flex (ciudades o áreas metropolitanas, a veces con el estado) y devuelves la zona "
                "horaria de cada una. Códigos permitidos: ET (Eastern), CT (Central), MT (Mountain con horario "
                "de verano), AZ (Arizona, sin horario de verano), PT (Pacific), AKT (Alaska), HT (Hawaii). "
                "Si no reconoces la región con seguridad, usa \"desconocida\". Responde solo JSON."
            ),
        },
        {
            "role": "user",
            "content": (
                "Devuelve {\"regiones\": [{\"region\": <nombre tal cual>, \"tz\": <código>}]} para:\n" + lista
            ),
        },
    ]


def preguntar_a_ia(regiones, config=None):
    """{region original: tz o 'desconocida'} para las regiones pedidas, en lotes."""
    config = config or ia_chat.obtener_config_ia()
    resultado = {}
    for desde in range(0, len(regiones), TAMANO_LOTE_IA):
        lote = regiones[desde : desde + TAMANO_LOTE_IA]
        data = ia_chat.completar_json(_mensajes_ia(lote), config, timeout=TIMEOUT_IA)
        por_clave = {clave_region(r): r for r in lote}
        for item in data.get("regiones") or []:
            if not isinstance(item, dict):
                continue
            original = por_clave.get(clave_region(item.get("region")))
            tz = str(item.get("tz") or "").strip().upper()
            if original:
                resultado[original] = tz if tz in TZ_VALIDAS else TZ_DESCONOCIDA
    return resultado


def completar_regiones_desconocidas(regiones, store=None, config_ia=None):
    """Zona horaria para regiones que la lista fija no resolvió.

    Devuelve {region original: tz} solo para las que se pudieron resolver (guardadas o
    respondidas por la IA). Nunca lanza: ante cualquier fallo devuelve lo que tenga.
    """
    candidatas = {}
    for region in regiones:
        if parece_nombre_de_region(region):
            candidatas.setdefault(clave_region(region), region)
    if not candidatas:
        return {}

    resultado = {}
    try:
        store = store or obtener_store()
        guardadas = store.buscar(candidatas.keys())
    except RegionesError as exc:
        logger.warning("Regiones aprendidas no disponibles: %s", exc)
        return {}

    for clave, fila in guardadas.items():
        if fila.get("tz") in TZ_VALIDAS:
            resultado[candidatas[clave]] = fila["tz"]

    nuevas = [r for c, r in candidatas.items() if c not in guardadas][:MAX_REGIONES_IA]
    if not nuevas:
        return resultado

    config_ia = config_ia or ia_chat.obtener_config_ia()
    if not config_ia.get("activa"):
        return resultado

    try:
        respuestas = preguntar_a_ia(nuevas, config_ia)
    except (ia_chat.IAConfigError, ia_chat.IARespuestaError, ia_chat.IARateLimitError) as exc:
        logger.warning("La IA no pudo resolver regiones nuevas: %s", exc)
        return resultado

    filas = [
        {
            "region": clave_region(original),
            "region_original": original,
            "tz": tz,
            "origen": "ia",
            "revisada": False,
        }
        for original, tz in respuestas.items()
    ]
    try:
        store.guardar_nuevas(filas)
    except RegionesError as exc:
        logger.warning("No se pudieron guardar las regiones aprendidas: %s", exc)

    for original, tz in respuestas.items():
        if tz in TZ_VALIDAS:
            resultado[original] = tz
    return resultado
