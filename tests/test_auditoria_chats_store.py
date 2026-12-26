from utils.auditoria_chats_store import MemoriaAuditoriaStore, SupabaseAuditoriaStore


def _chat(conversation_id, **extra):
    fila = {"conversation_id": conversation_id, "agente_id": 7, "agente_nombre": "Ana", "estado": "pendiente"}
    fila.update(extra)
    return fila


def _store_con_lote():
    store = MemoriaAuditoriaStore()
    lote = store.crear_lote({"etiqueta": "Semana", "estado": "muestreando"})
    return store, lote


def test_crear_obtener_y_listar_lotes():
    store, lote = _store_con_lote()
    assert lote["id"]
    assert store.obtener_lote(lote["id"])["etiqueta"] == "Semana"
    segundo = store.crear_lote({"etiqueta": "Otra"})
    assert [l["id"] for l in store.listar_lotes()] == [segundo["id"], lote["id"]]
    assert store.obtener_lote("no-existe") is None


def test_actualizar_lote():
    store, lote = _store_con_lote()
    store.actualizar_lote(lote["id"], {"estado": "auditando"})
    assert store.obtener_lote(lote["id"])["estado"] == "auditando"


def test_insertar_chats_ignora_conversacion_repetida():
    store, lote = _store_con_lote()
    assert store.insertar_chats([dict(_chat(1), batch_id=lote["id"]), dict(_chat(2), batch_id=lote["id"])]) == 2
    assert store.insertar_chats([dict(_chat(2), batch_id=lote["id"]), dict(_chat(3), batch_id=lote["id"])]) == 1
    assert sorted(c["conversation_id"] for c in store.listar_chats(lote["id"])) == [1, 2, 3]


def test_conversaciones_auditadas():
    store, lote = _store_con_lote()
    store.insertar_chats([dict(_chat(1), batch_id=lote["id"])])
    assert store.conversaciones_auditadas([1, 2]) == {1}


def test_tomar_siguiente_no_repite_fila():
    store, lote = _store_con_lote()
    store.insertar_chats([dict(_chat(1), batch_id=lote["id"]), dict(_chat(2), batch_id=lote["id"])])
    primero = store.tomar_siguiente(lote["id"], ("pendiente",), "procesando")
    segundo = store.tomar_siguiente(lote["id"], ("pendiente",), "procesando")
    assert primero["conversation_id"] != segundo["conversation_id"]
    assert store.tomar_siguiente(lote["id"], ("pendiente",), "procesando") is None
    assert store.obtener_chat(primero["id"])["estado"] == "procesando"


def test_actualizar_chat_cambia_updated_at():
    store, lote = _store_con_lote()
    store.insertar_chats([dict(_chat(1), batch_id=lote["id"])])
    chat = store.listar_chats(lote["id"])[0]
    actualizado = store.actualizar_chat(chat["id"], {"estado": "auditado", "ia_nota": 4})
    assert actualizado["ia_nota"] == 4
    assert actualizado["updated_at"] >= chat["updated_at"]


def test_borrar_lote_libera_conversaciones():
    store, lote = _store_con_lote()
    store.insertar_chats([dict(_chat(1), batch_id=lote["id"])])
    store.borrar_lote(lote["id"])
    assert store.obtener_lote(lote["id"]) is None
    assert store.conversaciones_auditadas([1]) == set()


def test_chats_para_historial_filtra_por_fecha():
    store, lote = _store_con_lote()
    store.insertar_chats(
        [
            dict(_chat(1, conversacion_fecha="2026-11-01T10:00:00+00:00"), batch_id=lote["id"]),
            dict(_chat(2, conversacion_fecha="2026-09-01T10:00:00+00:00"), batch_id=lote["id"]),
        ]
    )
    assert [c["conversation_id"] for c in store.chats_para_historial("2026-10-01T00:00:00+00:00")] == [1]


class _Respuesta:
    def __init__(self, data):
        self.data = data


class _Consulta:
    def __init__(self, registro, tabla, operacion, valores=None):
        self.registro = registro
        self.llamada = {"tabla": tabla, "operacion": operacion, "valores": valores, "filtros": []}
        registro.append(self.llamada)

    def select(self, *args):
        return self

    def eq(self, columna, valor):
        self.llamada["filtros"].append((columna, valor))
        return self

    def in_(self, columna, valores):
        self.llamada["filtros"].append((columna, tuple(valores)))
        return self

    def order(self, *args, **kwargs):
        return self

    def limit(self, *args):
        return self

    def execute(self):
        if self.llamada["operacion"] == "select":
            return _Respuesta([{"id": "c1", "estado": "pendiente"}])
        if self.llamada["operacion"] == "update":
            return _Respuesta([{"id": "c1", "estado": "procesando"}])
        return _Respuesta([])


class _Tabla:
    def __init__(self, registro, nombre):
        self.registro = registro
        self.nombre = nombre

    def select(self, *args):
        return _Consulta(self.registro, self.nombre, "select")

    def update(self, valores):
        return _Consulta(self.registro, self.nombre, "update", valores)


class _Cliente:
    def __init__(self):
        self.registro = []

    def table(self, nombre):
        return _Tabla(self.registro, nombre)


def test_supabase_tomar_siguiente_actualiza_condicionado_al_estado_anterior():
    cliente = _Cliente()
    store = SupabaseAuditoriaStore(cliente)
    fila = store.tomar_siguiente("lote-1", ("pendiente",), "procesando")
    assert fila["estado"] == "procesando"
    update = [l for l in cliente.registro if l["operacion"] == "update"][0]
    assert update["tabla"] == "chat_audits"
    assert update["valores"]["estado"] == "procesando"
    assert ("id", "c1") in update["filtros"]
    assert ("estado", "pendiente") in update["filtros"]


class _ConsultaPaginada:
    def __init__(self, filas, rangos):
        self.filas = filas
        self.rangos = rangos
        self.desde = 0
        self.hasta = None

    def select(self, *a):
        return self

    def eq(self, *a):
        return self

    def gte(self, *a):
        return self

    def order(self, *a, **k):
        return self

    def range(self, desde, hasta):
        self.rangos.append((desde, hasta))
        self.desde, self.hasta = desde, hasta
        return self

    def execute(self):
        hasta = self.hasta if self.hasta is not None else 999
        return _Respuesta(self.filas[self.desde : hasta + 1][:1000])


class _ClientePaginado:
    def __init__(self, filas):
        self.filas = filas
        self.rangos = []

    def table(self, nombre):
        return _ConsultaPaginada(self.filas, self.rangos)


def test_supabase_listar_chats_pagina_mas_de_1000():
    cliente = _ClientePaginado([{"id": str(i)} for i in range(1005)])
    assert len(SupabaseAuditoriaStore(cliente).listar_chats("lote")) == 1005
    assert cliente.rangos[:2] == [(0, 999), (1000, 1999)]


def test_supabase_historial_pagina_mas_de_1000():
    cliente = _ClientePaginado([{"id": str(i)} for i in range(2400)])
    assert len(SupabaseAuditoriaStore(cliente).chats_para_historial("2026-01-01")) == 2400


# Consumo de Supabase: las lecturas frecuentes no bajan las columnas pesadas.

import re  # noqa: E402
from pathlib import Path  # noqa: E402

from utils.auditoria_chats_store import COLUMNAS_LOTE  # noqa: E402


def test_listar_estados_chats_solo_trae_lo_liviano():
    store, lote = _store_con_lote()
    tokens = {"evaluacion": {"total": 900}}
    store.insertar_chats([dict(
        _chat(1, estado="auditado", por_revisar=True, transcripcion_tmp="texto largo", detalle={"x": 1},
              ia_resultado={"tokens": tokens, "criterios": [{"id": "saludo"}]}),
        batch_id=lote["id"],
    )])
    fila = store.listar_estados_chats(lote["id"])[0]
    assert fila["estado"] == "auditado" and fila["por_revisar"] is True and fila["agente_id"] == 7
    assert fila["conversation_id"] == 1 and fila["id"] and fila["updated_at"]
    assert fila["ia_resultado"] == {"tokens": tokens}
    assert "detalle" not in fila and "transcripcion_tmp" not in fila


def test_estados_de_agente_solo_trae_la_columna_estado():
    store, lote = _store_con_lote()
    store.insertar_chats([dict(_chat(1, estado="descartado"), batch_id=lote["id"]), dict(_chat(2), batch_id=lote["id"]),
                          dict(_chat(3, agente_id=8), batch_id=lote["id"])])
    assert sorted(store.estados_de_agente(lote["id"], 7)) == ["descartado", "pendiente"]
    cliente = _ClienteColumnas([{"estado": "leido"}])
    assert SupabaseAuditoriaStore(cliente).estados_de_agente("lote", 7) == ["leido"]
    assert cliente.registro == ["estado"]


def test_contar_chats_sin_descartados():
    store, lote = _store_con_lote()
    estados = ["auditado", "revisado", "pendiente", "error", "descartado"]
    store.insertar_chats([dict(_chat(i, estado=e), batch_id=lote["id"]) for i, e in enumerate(estados)])
    assert store.contar_chats(lote["id"]) == {"total": 4, "auditados": 2}


def test_supabase_contar_chats_no_baja_filas():
    class Consulta:
        pedidos = []

        def select(self, *columnas, count=None, head=None):
            self.pedidos.append((count, head))
            return self

        def eq(self, *a):
            return self

        def neq(self, columna, valor):
            self.total = 350
            return self

        def in_(self, columna, valores):
            self.total = 120
            return self

        def execute(self):
            return type("R", (), {"data": [], "count": self.total})()

    cliente = type("C", (), {"table": lambda self, nombre: Consulta()})()
    assert SupabaseAuditoriaStore(cliente).contar_chats("lote") == {"total": 350, "auditados": 120}
    assert Consulta.pedidos == [("exact", True)] * 2


def test_obtener_lote_sin_reservas_salvo_que_se_pidan():
    store, lote = _store_con_lote()
    store.actualizar_lote(lote["id"], {"reservas": {"7": [{"id": 5}]}, "en_cola": True})
    assert "reservas" not in store.obtener_lote(lote["id"])
    assert store.obtener_lote(lote["id"], con_reservas=True)["reservas"] == {"7": [{"id": 5}]}
    assert "reservas" not in store.listar_lotes()[0]
    assert "reservas" not in store.lotes_en_cola()[0]


class _ConsultaColumnas:
    def __init__(self, registro, filas):
        self.registro, self.filas = registro, filas

    def select(self, columnas):
        self.registro.append(columnas)
        return self

    def eq(self, *a):
        return self

    def order(self, *a, **k):
        return self

    def limit(self, *a):
        return self

    def range(self, *a):
        return self

    def execute(self):
        return _Respuesta(self.filas)


class _ClienteColumnas:
    def __init__(self, filas):
        self.registro, self.filas = [], filas

    def table(self, nombre):
        return _ConsultaColumnas(self.registro, self.filas)


def test_supabase_estados_de_chats_no_bajan_columnas_pesadas():
    cliente = _ClienteColumnas([{"id": "c1", "estado": "auditado", "tokens": {"total": 5}},
                                {"id": "c2", "estado": "pendiente", "tokens": None}])
    filas = SupabaseAuditoriaStore(cliente).listar_estados_chats("lote")
    columnas = cliente.registro[0]
    assert "*" not in columnas and "ia_resultado->tokens" in columnas
    assert "detalle" not in columnas and "transcripcion_tmp" not in columnas
    assert filas[0]["ia_resultado"] == {"tokens": {"total": 5}} and filas[1]["ia_resultado"] == {}
    assert "tokens" not in filas[0]


def test_supabase_lotes_no_bajan_las_reservas():
    cliente = _ClienteColumnas([{"id": "l1"}])
    store = SupabaseAuditoriaStore(cliente)
    store.obtener_lote("l1")
    store.listar_lotes()
    store.lotes_en_cola()
    assert cliente.registro == [COLUMNAS_LOTE] * 3
    store.obtener_lote("l1", con_reservas=True)
    assert cliente.registro[-1] == "*"


def test_columnas_lote_cubren_el_esquema():
    """Si se agrega una columna a chat_audit_batches hay que sumarla a COLUMNAS_LOTE (salvo las reservas)."""
    sql = (Path(__file__).resolve().parent.parent / "supabase_chat_audits.sql").read_text(encoding="utf-8")
    crear = re.search(r"create table if not exists public\.chat_audit_batches \((.*?)\n\);", sql, re.S).group(1)
    restricciones = ("check", "constraint", "primary", "unique")
    columnas = {linea.split()[0] for linea in crear.strip().splitlines() if linea.strip()} - set(restricciones)
    columnas |= set(re.findall(r"alter table public\.chat_audit_batches add column if not exists (\w+)", sql))
    assert set(COLUMNAS_LOTE.split(",")) == columnas - {"reservas"}
