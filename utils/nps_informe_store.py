"""Criterios versionados e informes ejecutivos de NPS: Supabase en producción y memoria en Modo prueba."""

import copy
import os
import uuid
from datetime import datetime, timezone

TABLA_CRITERIOS = "nps_ai_criteria"
TABLA_INFORMES = "nps_ai_reports"


class NpsInformeError(Exception):
    pass


class NpsInformeConfigError(NpsInformeError):
    pass


def _ahora_iso():
    return datetime.now(timezone.utc).isoformat()


class SupabaseNpsInformeStore:
    def __init__(self, client):
        self.client = client

    @classmethod
    def from_env(cls):
        url = (os.getenv("SUPABASE_URL") or "").strip()
        service_role_key = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not url or not service_role_key:
            raise NpsInformeConfigError(
                "Configura SUPABASE_URL y SUPABASE_SERVICE_ROLE_KEY para guardar criterios e informes de NPS."
            )
        try:
            from supabase import create_client
        except ImportError as exc:
            raise NpsInformeConfigError("La dependencia 'supabase' no está instalada en el entorno.") from exc
        return cls(create_client(url, service_role_key))

    def _execute(self, query):
        try:
            response = query.execute()
        except Exception as exc:
            raise NpsInformeError(
                f"No se pudo consultar Supabase: {exc}. Verifica que existan las tablas de supabase_nps_ai.sql."
            ) from exc
        return getattr(response, "data", None) or []

    def _uno(self, query):
        data = self._execute(query)
        return data[0] if data else None

    # Criterios ------------------------------------------------------------

    def criterio_activo(self):
        return self._uno(self.client.table(TABLA_CRITERIOS).select("*").eq("activo", True).limit(1))

    def versiones_criterio(self):
        return self._execute(self.client.table(TABLA_CRITERIOS).select("*").order("version", desc=True).limit(50))

    def guardar_criterio(self, texto, creado_por):
        ultima = self._uno(self.client.table(TABLA_CRITERIOS).select("version").order("version", desc=True).limit(1))
        version = (ultima["version"] if ultima else 0) + 1
        fila = self._uno(self.client.table(TABLA_CRITERIOS).insert(
            {"version": version, "texto": texto, "activo": False, "creado_por": creado_por}
        ))
        return self.activar_criterio(version) or fila

    def activar_criterio(self, version):
        if not self._uno(self.client.table(TABLA_CRITERIOS).select("version").eq("version", version).limit(1)):
            return None
        self._execute(self.client.table(TABLA_CRITERIOS).update({"activo": False}).eq("activo", True))
        return self._uno(self.client.table(TABLA_CRITERIOS).update({"activo": True}).eq("version", version))

    # Informes -------------------------------------------------------------

    def guardar_informe(self, fila):
        return self._uno(self.client.table(TABLA_INFORMES).insert(fila))

    def obtener_informe(self, informe_id):
        try:
            uuid.UUID(str(informe_id))
        except ValueError:
            return None
        return self._uno(self.client.table(TABLA_INFORMES).select("*").eq("id", str(informe_id)).limit(1))

    def listar_informes(self, limite=20):
        return self._execute(
            self.client.table(TABLA_INFORMES)
            .select("id,tipo,periodo_inicio,periodo_fin,etiqueta,criterio_version,modelo,creado_por,created_at")
            .order("created_at", desc=True)
            .limit(limite)
        )


class MemoriaNpsInformeStore:
    """Misma interfaz en memoria: pruebas y Modo prueba (no guarda nada real)."""

    def __init__(self):
        self.criterios = {}
        self.informes = {}
        self._orden = 0

    def criterio_activo(self):
        activos = [c for c in self.criterios.values() if c["activo"]]
        return copy.deepcopy(activos[0]) if activos else None

    def versiones_criterio(self):
        return copy.deepcopy(sorted(self.criterios.values(), key=lambda c: c["version"], reverse=True))

    def guardar_criterio(self, texto, creado_por):
        version = max(self.criterios, default=0) + 1
        self.criterios[version] = {"version": version, "texto": texto, "activo": False, "creado_por": creado_por,
                                   "created_at": _ahora_iso()}
        return self.activar_criterio(version)

    def activar_criterio(self, version):
        if version not in self.criterios:
            return None
        for criterio in self.criterios.values():
            criterio["activo"] = criterio["version"] == version
        return copy.deepcopy(self.criterios[version])

    def guardar_informe(self, fila):
        self._orden += 1
        informe = dict(copy.deepcopy(fila), id=str(uuid.uuid4()), created_at=_ahora_iso(), _orden=self._orden)
        self.informes[informe["id"]] = informe
        return copy.deepcopy(informe)

    def obtener_informe(self, informe_id):
        informe = self.informes.get(str(informe_id))
        return copy.deepcopy(informe) if informe else None

    def listar_informes(self, limite=20):
        return copy.deepcopy(sorted(self.informes.values(), key=lambda i: i["_orden"], reverse=True)[:limite])


def obtener_store():
    return SupabaseNpsInformeStore.from_env()
