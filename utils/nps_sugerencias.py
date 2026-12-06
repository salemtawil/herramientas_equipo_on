"""Sugerencias de los usuarios en los comentarios de NPS: detección por frases y almacén de su revisión.

La detección es una regla de frases (rápida y sin IA); se equivoca a veces, por eso un comentario se puede
marcar a mano como sugerencia y una detectada se puede descartar. La lista de frases se ajusta aquí.
"""

import copy
import os
import re
from datetime import datetime, timezone

from utils.nps_comentarios import normalizar_texto

# Frases ya normalizadas (minúsculas y sin acentos). Se buscan como palabras completas.
FRASES_SUGERENCIA = [
    "deberian", "deberia", "debieran", "deberian de",
    "seria bueno", "seria mejor", "seria genial", "seria excelente", "seria ideal", "seria bueno que",
    "estaria bien", "estaria bueno", "estaria genial",
    "me gustaria", "nos gustaria", "quisiera que", "quisieramos",
    "agreguen", "agregar", "anadan", "anadir", "incluyan", "pongan", "pueden poner", "podrian poner",
    "podrian", "pudieran", "deberian poner",
    "sugiero", "sugerencia", "sugerir", "recomiendo", "recomendaria",
    "ojala", "faltaria", "hace falta", "falta una opcion", "falta la opcion",
    "mejoren", "mejorar", "que mejoren", "tengan en cuenta",
]
_PATRON = re.compile(r"\b(" + "|".join(sorted({re.escape(f) for f in FRASES_SUGERENCIA}, key=len, reverse=True)) + r")\b")

ESTADOS = {"nueva": "Nueva", "revisada": "Revisada", "escalada": "Escalada", "descartada": "Descartada"}
FILTROS_ESTADO = {"nueva": "Nuevas", "revisada": "Revisadas", "escalada": "Escaladas", "descartada": "Descartadas",
                  "todas": "Todas"}
DESTINOS = {"gerencia": "Gerencia", "dev": "Dev"}
TABLA = "nps_suggestions"


def es_sugerencia(texto):
    """True si el comentario contiene alguna frase típica de sugerencia."""
    return bool(_PATRON.search(normalizar_texto(texto)))


def frase_detectada(texto):
    coincidencia = _PATRON.search(normalizar_texto(texto))
    return coincidencia.group(1) if coincidencia else ""


def estado_de(fila_guardada):
    return (fila_guardada or {}).get("estado") or "nueva"


# ---------------------------------------------------------------------------
# Almacén
# ---------------------------------------------------------------------------


class NpsSugerenciasError(Exception):
    pass


class NpsSugerenciasConfigError(NpsSugerenciasError):
    pass


def _ahora_iso():
    return datetime.now(timezone.utc).isoformat()


def _preparar(datos):
    """Si se escala a algún destino, el estado pasa a «escalada» y se fecha el escalado."""
    datos = dict(datos)
    if datos.get("escalar_gerencia") or datos.get("escalar_dev"):
        datos["estado"] = "escalada"
    return datos


class SupabaseNpsSugerenciasStore:
    def __init__(self, client):
        self.client = client

    @classmethod
    def from_env(cls):
        url = (os.getenv("SUPABASE_URL") or "").strip()
        service_role_key = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not url or not service_role_key:
            raise NpsSugerenciasConfigError(
                "Configura SUPABASE_URL y SUPABASE_SERVICE_ROLE_KEY para guardar la revisión de sugerencias."
            )
        try:
            from supabase import create_client
        except ImportError as exc:
            raise NpsSugerenciasConfigError("La dependencia 'supabase' no está instalada en el entorno.") from exc
        return cls(create_client(url, service_role_key))

    def _execute(self, query):
        try:
            response = query.execute()
        except Exception as exc:
            raise NpsSugerenciasError(
                f"No se pudo consultar Supabase: {exc}. Verifica que exista la tabla de supabase_nps_suggestions.sql."
            ) from exc
        return getattr(response, "data", None) or []

    def sugerencias(self, claves):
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
        datos = _preparar(datos)
        fila = dict(datos, sistema=sistema, respuesta_id=respuesta_id, updated_at=_ahora_iso())
        if datos.get("estado") == "escalada":
            previa = self.sugerencias([(sistema, respuesta_id)]).get((sistema, respuesta_id)) or {}
            fila["escalado_en"] = previa.get("escalado_en") or _ahora_iso()
        data = self._execute(self.client.table(TABLA).upsert(fila, on_conflict="sistema,respuesta_id"))
        return data[0] if data else fila

    def escaladas(self, destino, desde_iso, hasta_iso):
        columna = "escalar_gerencia" if destino == "gerencia" else "escalar_dev"
        return self._execute(
            self.client.table(TABLA).select("*").eq(columna, True)
            .gte("escalado_en", desde_iso).lte("escalado_en", hasta_iso)
            .order("sistema").order("escalado_en", desc=True).limit(2000)
        )


class MemoriaNpsSugerenciasStore:
    """Misma interfaz en memoria: pruebas y Modo prueba (no guarda nada real)."""

    def __init__(self):
        self.filas = {}

    def sugerencias(self, claves):
        return {tuple(c): copy.deepcopy(self.filas[tuple(c)]) for c in claves if tuple(c) in self.filas}

    def guardar(self, sistema, respuesta_id, datos):
        datos = _preparar(datos)
        clave = (sistema, respuesta_id)
        anterior = self.filas.get(clave, {"created_at": _ahora_iso()})
        fila = dict(anterior, **copy.deepcopy(datos), sistema=sistema, respuesta_id=respuesta_id, updated_at=_ahora_iso())
        if fila.get("estado") == "escalada" and not fila.get("escalado_en"):
            fila["escalado_en"] = _ahora_iso()
        self.filas[clave] = fila
        return copy.deepcopy(fila)

    def escaladas(self, destino, desde_iso, hasta_iso):
        columna = "escalar_gerencia" if destino == "gerencia" else "escalar_dev"
        filas = [
            f for f in self.filas.values()
            if f.get(columna) and f.get("escalado_en") and desde_iso <= f["escalado_en"] <= hasta_iso
        ]
        filas.sort(key=lambda f: (f["sistema"], f["escalado_en"]), reverse=False)
        return copy.deepcopy(filas)


def obtener_store():
    return SupabaseNpsSugerenciasStore.from_env()
