from datetime import date
from types import SimpleNamespace

import pytest

from utils.auditoria_csat_store import (
    AuditoriaCsatConfigError,
    MemoriaCsatStore,
    RETENCION_SEMANAS,
    SupabaseCsatStore,
    obtener_store_csat,
)

D1, D7 = date(2026, 11, 16), date(2026, 11, 22)


@pytest.fixture
def store():
    return MemoriaCsatStore()


def test_guardar_con_period_id_actualiza_esa_auditoria(store):
    a = store.guardar_periodo("semana_pasada", D1, D7, {"csat_real": 80.0})
    b = store.guardar_periodo("semana_pasada", D1, D7, {"csat_real": 82.0}, period_id=a["id"])
    assert a["id"] == b["id"]
    assert store.obtener_periodo(a["id"])["csat_real"] == 82.0
    assert len(store.listar_periodos()) == 1


def test_varias_auditorias_del_mismo_periodo_la_primera_es_oficial(store):
    a = store.guardar_periodo("semana_pasada", D1, D7, {"csat_real": 80.0})
    b = store.guardar_periodo("semana_pasada", D1, D7, {"csat_real": 85.0})
    assert a["id"] != b["id"]
    assert a["oficial"] is True and b["oficial"] is False
    assert store.buscar_periodo(D1, D7)["id"] == a["id"]
    assert len(store.listar_periodos()) == 2
    assert [p["id"] for p in store.listar_periodos(solo_oficiales=True)] == [a["id"]]


def test_marcar_oficial_cambia_cual_cuenta(store):
    a = store.guardar_periodo("semana_pasada", D1, D7, {})
    b = store.guardar_periodo("semana_pasada", D1, D7, {})
    otro = store.guardar_periodo("semana_pasada", date(2026, 10, 1), date(2026, 10, 7), {})
    assert store.marcar_oficial(b["id"])["oficial"] is True
    assert store.obtener_periodo(a["id"])["oficial"] is False
    assert store.buscar_periodo(D1, D7)["id"] == b["id"]
    assert store.obtener_periodo(otro["id"])["oficial"] is True
    assert store.marcar_oficial("no-existe") is None


def test_fechas_se_guardan_como_iso_y_se_busca_por_fechas(store):
    p = store.guardar_periodo("semana_pasada", D1, D7, {"total_encuestas": 10})
    assert p["fecha_inicio"] == "2026-11-16" and p["fecha_fin"] == "2026-11-22"
    assert store.buscar_periodo(D1, D7)["id"] == p["id"]
    assert store.buscar_periodo(D1, date(2026, 11, 30)) is None
    assert store.obtener_periodo("no-existe") is None


def test_listar_periodos_mas_recientes_primero_y_limite(store):
    store.guardar_periodo("a", date(2026, 10, 1), date(2026, 10, 7), {})
    store.guardar_periodo("b", D1, D7, {})
    assert [p["fecha_fin"] for p in store.listar_periodos()] == ["2026-11-22", "2026-10-07"]
    assert len(store.listar_periodos(limite=1)) == 1


def test_reemplazar_negativos_borra_los_que_ya_no_vienen(store):
    pid = store.guardar_periodo("semana_pasada", D1, D7, {})["id"]
    store.reemplazar_negativos(pid, [{"survey_id": 1}, {"survey_id": 2}])
    store.reemplazar_negativos(pid, [{"survey_id": 1}])
    assert [n["survey_id"] for n in store.negativos(pid)] == [1]


def test_reemplazar_negativos_actualiza_existentes(store):
    pid = store.guardar_periodo("semana_pasada", D1, D7, {})["id"]
    store.reemplazar_negativos(pid, [{"survey_id": 1, "decision_final": None}])
    store.reemplazar_negativos(pid, [{"survey_id": 1, "decision_final": "excluir"}])
    filas = store.negativos(pid)
    assert len(filas) == 1 and filas[0]["decision_final"] == "excluir"


def test_negativos_son_por_periodo(store):
    p1 = store.guardar_periodo("a", D1, D7, {})["id"]
    p2 = store.guardar_periodo("b", date(2026, 10, 1), date(2026, 10, 7), {})["id"]
    store.reemplazar_negativos(p1, [{"survey_id": 1}])
    store.reemplazar_negativos(p2, [{"survey_id": 1}, {"survey_id": 2}])
    store.reemplazar_negativos(p1, [])
    assert store.negativos(p1) == []
    assert len(store.negativos(p2)) == 2


def test_borrar_vencidos_respeta_12_semanas(store):
    viejo = store.guardar_periodo("semana_pasada", date(2026, 8, 1), date(2026, 8, 7), {})["id"]
    store.guardar_periodo("semana_pasada", D1, D7, {})
    store.reemplazar_negativos(viejo, [{"survey_id": 9}])
    assert store.borrar_vencidos(date(2026, 11, 25)) == 1
    assert len(store.listar_periodos()) == 1
    assert store.negativos(viejo) == []


def test_obtener_store_csat_sin_config_da_error_en_espanol(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    with pytest.raises(AuditoriaCsatConfigError, match="SUPABASE_URL"):
        obtener_store_csat()


def test_retencion_por_defecto_es_12_semanas():
    assert RETENCION_SEMANAS == 12


def test_obtener_periodo_con_id_no_uuid_devuelve_none(store):
    assert store.obtener_periodo("abc") is None
    fake = FakeClient()
    assert SupabaseCsatStore(fake).obtener_periodo("abc") is None
    assert fake.consultas == []


class FakeQuery:
    def __init__(self, cliente, tabla):
        self.cliente, self.tabla, self.llamadas = cliente, tabla, []

    def __getattr__(self, nombre):
        def metodo(*args, **kwargs):
            self.llamadas.append((nombre, args, kwargs))
            return self

        return metodo

    def execute(self):
        self.cliente.consultas.append(self)
        accion = next((n for n, _, _ in self.llamadas if n in ("upsert", "insert", "update", "delete", "select")), None)
        return SimpleNamespace(data=self.cliente.respuestas.get((self.tabla, accion), []))

    def llamada(self, nombre):
        return next((a, k) for n, a, k in self.llamadas if n == nombre)


class FakeClient:
    def __init__(self, respuestas=None):
        self.respuestas, self.consultas = respuestas or {}, []

    def table(self, nombre):
        return FakeQuery(self, nombre)


def test_supabase_guardar_periodo_nuevo_inserta_oficial_si_no_hay_otro():
    fake = FakeClient({("csat_audit_periods", "insert"): [{"id": "x"}]})
    fila = SupabaseCsatStore(fake).guardar_periodo("semana_pasada", D1, D7, {"csat_real": 80.0})
    assert fila == {"id": "x"}
    args, _ = fake.consultas[-1].llamada("insert")
    assert args[0]["fecha_inicio"] == "2026-11-16" and args[0]["fecha_fin"] == "2026-11-22"
    assert args[0]["csat_real"] == 80.0 and args[0]["oficial"] is True


def test_supabase_guardar_periodo_ya_auditado_inserta_no_oficial():
    fake = FakeClient({("csat_audit_periods", "select"): [{"id": "a", "oficial": True}],
                       ("csat_audit_periods", "insert"): [{"id": "b"}]})
    SupabaseCsatStore(fake).guardar_periodo("semana_pasada", D1, D7, {})
    args, _ = fake.consultas[-1].llamada("insert")
    assert args[0]["oficial"] is False


def test_supabase_guardar_con_period_id_actualiza_por_id():
    pid = "11111111-1111-1111-1111-111111111111"
    fake = FakeClient({("csat_audit_periods", "update"): [{"id": pid}]})
    assert SupabaseCsatStore(fake).guardar_periodo("semana_pasada", D1, D7, {"csat_real": 1.0}, period_id=pid) == {"id": pid}
    consulta = fake.consultas[-1]
    assert consulta.llamada("update")[0][0]["csat_real"] == 1.0
    assert consulta.llamada("eq")[0] == ("id", pid)
    assert "oficial" not in consulta.llamada("update")[0][0]


def test_supabase_reemplazar_negativos_upsert_y_borra_sobrantes():
    fake = FakeClient({("csat_audit_negatives", "select"): [{"survey_id": 1}, {"survey_id": 2}, {"survey_id": 3}]})
    SupabaseCsatStore(fake).reemplazar_negativos("p1", [{"survey_id": 1}])
    upsert, borrado = fake.consultas[0], fake.consultas[-1]
    args, kwargs = upsert.llamada("upsert")
    assert kwargs["on_conflict"] == "period_id,survey_id"
    assert args[0][0]["period_id"] == "p1" and args[0][0]["survey_id"] == 1
    assert borrado.llamada("delete") and borrado.llamada("in_")[0] == ("survey_id", [2, 3])
    assert borrado.llamada("eq")[0] == ("period_id", "p1")


def test_supabase_reemplazar_negativos_vacio_borra_todos_los_del_periodo():
    fake = FakeClient({("csat_audit_negatives", "select"): [{"survey_id": 5}, {"survey_id": 6}]})
    SupabaseCsatStore(fake).reemplazar_negativos("p1", [])
    assert not any(q.llamadas and q.llamadas[0][0] == "upsert" for q in fake.consultas)
    assert fake.consultas[-1].llamada("in_")[0] == ("survey_id", [5, 6])
