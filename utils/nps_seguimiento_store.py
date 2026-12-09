"""Seguimiento de detractores de NPS: Supabase en producción y memoria en Modo prueba."""

import copy
import os
from datetime import datetime, timezone

TABLA = "nps_followups"
# «Sin respuesta»: se llamó (o se dejó mensaje) pero el usuario no contestó; queda para reintentar.
ESTADOS = {"pendiente": "Pendiente", "no_contesto": "Sin respuesta", "contactado": "Contactado", "resuelto": "Resuelto"}


class NpsError(Exception):
    pass


class NpsConfigError(NpsError):
    pass


def _ahora_iso():
    return datetime.now(timezone.utc).isoformat()


class SupabaseNpsStore:
    def __init__(self, client):
        self.client = client

    @classmethod
    def from_env(cls):
        url = (os.getenv("SUPABASE_URL") or "").strip()
        service_role_key = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not url or not service_role_key:
            raise NpsConfigError(
                "Configura SUPABASE_URL y SUPABASE_SERVICE_ROLE_KEY para guardar el seguimiento de detractores."
            )
        try:
            from supabase import create_client
        except ImportError as exc:
            raise NpsConfigError("La dependencia 'supabase' no está instalada en el entorno.") from exc
        return cls(create_client(url, service_role_key))

    def _execute(self, query):
        try:
            response = query.execute()
        except Exception as exc:
            raise NpsError(
                f"No se pudo consultar Supabase: {exc}. Verifica que se haya ejecutado supabase_nps_followups.sql "
                "(completo, incluido el estado «no_contesto»)."
            ) from exc
        return getattr(response, "data", None) or []

    def seguimientos(self, claves):
        """Filas guardadas para los pares (sistema, respuesta_id) pedidos."""
        por_sistema = {}
        for sistema, respuesta_id in claves:
            por_sistema.setdefault(sistema, []).append(respuesta_id)
        filas = {}
        for sistema, ids in por_sistema.items():
            for desde in range(0, len(ids), 200):
                for fila in self._execute(
                    self.client.table(TABLA).select("*").eq("sistema", sistema).in_("respuesta_id", ids[desde : desde + 200])
                ):
                    filas[(fila["sistema"], fila["respuesta_id"])] = fila
        return filas

    def guardar(self, sistema, respuesta_id, datos):
        fila = dict(datos, sistema=sistema, respuesta_id=respuesta_id, updated_at=_ahora_iso())
        data = self._execute(self.client.table(TABLA).upsert(fila, on_conflict="sistema,respuesta_id"))
        return data[0] if data else fila


class MemoriaNpsStore:
    """Misma interfaz en memoria: para pruebas y Modo prueba (no guarda nada real)."""

    def __init__(self):
        self.filas = {}

    def seguimientos(self, claves):
        return {tuple(c): copy.deepcopy(self.filas[tuple(c)]) for c in claves if tuple(c) in self.filas}

    def guardar(self, sistema, respuesta_id, datos):
        clave = (sistema, respuesta_id)
        anterior = self.filas.get(clave, {"created_at": _ahora_iso()})
        self.filas[clave] = dict(anterior, **copy.deepcopy(datos), sistema=sistema, respuesta_id=respuesta_id,
                                 updated_at=_ahora_iso())
        return copy.deepcopy(self.filas[clave])


def obtener_store():
    return SupabaseNpsStore.from_env()
