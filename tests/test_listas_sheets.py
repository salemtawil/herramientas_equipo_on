from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from utils import listas_sheets as ls

ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abc"
OTRO_ID = "2ZyXwVuTsRqPoNmLkJiHgFeDcBa9876543210"
BASE = f"https://docs.google.com/spreadsheets/d/{ID}/edit"
AHORA = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)


def _form(**cambios):
    form = {"link": BASE, "nombre": "Lista", "responsable": "Ana", "nota": "", "estado": "pendiente"}
    form.update(cambios)
    return form


def _datos(**cambios):
    return ls.validar_lista(_form(**cambios))


@pytest.mark.parametrize("texto, url", [
    (BASE, BASE),
    (f"  {BASE}  \n", BASE),
    (f"https://docs.google.com/spreadsheets/u/1/d/{ID}/edit", BASE),
    (f"https://docs.google.com/spreadsheets/d/{ID}", BASE),
    (f"{BASE}?usp=sharing", BASE),
    (f"docs.google.com/spreadsheets/d/{ID}/edit", BASE),
    (f"http://docs.google.com/spreadsheets/d/{ID}/view", BASE),
    (f"{BASE}#gid=123", f"{BASE}#gid=123"),
    (f"{BASE}?gid=45", f"{BASE}#gid=45"),
    (f"{BASE}?gid=45#gid=123", f"{BASE}#gid=123"),
    (f"{BASE}?usp=sharing&resourcekey=0-aB_c#gid=7", f"{BASE}?resourcekey=0-aB_c#gid=7"),
    (f"{BASE}?resourcekey=<x>#gid=abc", BASE),
])
def test_normalizar_link_acepta(texto, url):
    assert ls.normalizar_link(texto) == (ID, url)


@pytest.mark.parametrize("texto", [
    "",
    None,
    "hola",
    "javascript:alert(1)",
    f"javascript://docs.google.com/spreadsheets/d/{ID}",
    f"ftp://docs.google.com/spreadsheets/d/{ID}",
    f"https://docs.google.com.evil.com/spreadsheets/d/{ID}/edit",
    f"https://evil.com/docs.google.com/spreadsheets/d/{ID}",
    f"https://evil.com@docs.google.com/spreadsheets/d/{ID}",
    f"https://docs.google.com/document/d/{ID}/edit",
    "https://docs.google.com/spreadsheets/d/e/2PACX-1vQabcdefghijklmnopqrstuvwxyz/pubhtml",
    "https://docs.google.com/spreadsheets/d/corto/edit",
    f"https://[docs.google.com/spreadsheets/d/{ID}",
])
def test_normalizar_link_rechaza(texto):
    with pytest.raises(ValueError, match="Google Sheet"):
        ls.normalizar_link(texto)


def test_validar_lista_recorta_y_devuelve_los_campos():
    datos = ls.validar_lista(_form(link=f" {BASE} ", nombre="  Lista A ", responsable=" Ana ", nota=" a\r\nb "))
    assert datos == {"sheet_id": ID, "url": BASE, "nombre": "Lista A", "responsable": "Ana",
                     "nota": "a\nb", "estado": "pendiente"}


@pytest.mark.parametrize("cambios", [
    {"nombre": "   "},
    {"nombre": "x" * 121},
    {"responsable": "x" * 81},
    {"nota": "x" * 501},
    {"link": BASE + "?" + "x" * 2000},
    {"link": "https://example.com"},
    {"estado": "borrada"},
])
def test_validar_lista_rechaza(cambios):
    with pytest.raises(ValueError):
        ls.validar_lista(_form(**cambios))


def test_validar_lista_admite_los_maximos():
    datos = ls.validar_lista(_form(nombre="x" * 120, responsable="x" * 80, nota="x" * 500))
    assert len(datos["nota"]) == 500


@pytest.mark.parametrize("estado, dias, esperado", [
    ("pendiente", 8, True),
    ("en_uso", 8, True),
    ("pendiente", 6, False),
    ("terminada", 30, False),
    ("archivada", 30, False),
])
def test_esta_olvidada(estado, dias, esperado):
    fila = {"estado": estado, "updated_at": (AHORA - timedelta(days=dias)).isoformat()}
    assert ls.esta_olvidada(fila, AHORA) is esperado


@pytest.mark.parametrize("fecha", [None, "", "ayer", 5])
def test_esta_olvidada_sin_fecha_legible(fecha):
    assert ls.esta_olvidada({"estado": "pendiente", "updated_at": fecha}, AHORA) is False


@pytest.mark.parametrize("fecha, texto", [
    ("2026-12-30T12:00:00+00:00", "hoy"),
    ("2026-12-30T03:00:00+00:00", "ayer"),  # 29/12 a las 23:00 en Caracas
    ("2026-12-27T12:00:00Z", "hace 3 días"),
    ("2026-12-31T12:00:00+00:00", "hoy"),
    ("", ""),
])
def test_hace_cuanto_en_hora_de_caracas(fecha, texto):
    assert ls.hace_cuanto(fecha, AHORA) == texto


def test_filtrar_por_estado_y_texto():
    filas = [
        {"nombre": "Región Sur", "responsable": "José", "nota": "llamar", "estado": "pendiente"},
        {"nombre": "Norte", "responsable": "Ana", "nota": "", "estado": "archivada"},
        {"nombre": "Centro", "responsable": "", "nota": "region", "estado": "terminada"},
    ]
    nombres = lambda **kw: [f["nombre"] for f in ls.filtrar(filas, **kw)]
    assert nombres() == ["Región Sur", "Centro"]
    assert nombres(estado="cualquiera") == ["Región Sur", "Centro"]
    assert nombres(estado="todas") == ["Región Sur", "Norte", "Centro"]
    assert nombres(estado="archivada") == ["Norte"]
    assert nombres(q="REGION") == ["Región Sur", "Centro"]
    assert nombres(q="jose  sur") == ["Región Sur"]
    assert nombres(q="jose norte", estado="todas") == []


def test_memoria_crear_listar_obtener_y_actualizar():
    store = ls.MemoriaListasStore()
    a = store.crear(_datos(nombre="A"))
    b = store.crear(_datos(nombre="B", link=BASE.replace(ID, OTRO_ID)))
    store.filas[a["id"]]["updated_at"] = "2026-01-01T00:00:00+00:00"
    assert [f["nombre"] for f in store.listar()] == ["B", "A"]
    assert store.obtener(a["id"])["nombre"] == "A"
    assert store.por_sheet(OTRO_ID)["id"] == b["id"]
    assert store.por_sheet("no") is None and store.obtener("no") is None

    nueva = store.actualizar(a["id"], {"estado": "en_uso"})
    assert nueva["estado"] == "en_uso" and nueva["updated_at"] > "2026-01-01T00:00:00+00:00"
    assert [f["nombre"] for f in store.listar()] == ["A", "B"]
    assert store.actualizar("no", {"estado": "en_uso"}) is None


def test_memoria_no_duplica_el_sheet():
    store = ls.MemoriaListasStore()
    a = store.crear(_datos(link=f"{BASE}#gid=1"))
    b = store.crear(_datos(link=BASE.replace(ID, OTRO_ID)))
    with pytest.raises(ls.ListaDuplicada):
        store.crear(_datos(link=f"{BASE}#gid=2"))
    with pytest.raises(ls.ListaDuplicada):
        store.actualizar(b["id"], _datos())
    assert store.actualizar(a["id"], _datos(nombre="Otro"))["nombre"] == "Otro"
    assert len(store.filas) == 2


def _cliente_que_falla(mensaje, code=None):
    error = Exception(mensaje)
    error.code = code
    cliente = MagicMock()
    consulta = cliente.table.return_value
    for metodo in ("select", "insert", "update", "eq", "order", "limit"):
        getattr(consulta, metodo).return_value = consulta
    consulta.execute.side_effect = error
    return cliente


@pytest.mark.parametrize("operacion", [
    lambda s: s.crear({"sheet_id": ID}),
    lambda s: s.actualizar("x", {"sheet_id": ID}),
])
def test_supabase_23505_es_duplicada(operacion):
    cliente = _cliente_que_falla("duplicate key value violates unique constraint", "23505")
    with pytest.raises(ls.ListaDuplicada):
        operacion(ls.SupabaseListasStore(cliente))


def test_supabase_sin_tabla_pide_el_sql():
    store = ls.SupabaseListasStore(_cliente_que_falla("PGRST205 Could not find the table"))
    with pytest.raises(ls.ListasError, match="supabase_listas_sheets.sql"):
        store.listar()


def test_supabase_otro_fallo_no_muestra_la_excepcion():
    store = ls.SupabaseListasStore(_cliente_que_falla("secreto https://interno.local"))
    with pytest.raises(ls.ListasError) as info:
        store.listar()
    assert "secreto" not in str(info.value)
    assert not isinstance(info.value, ls.ListaDuplicada)


def test_supabase_consultas():
    cliente = MagicMock()
    consulta = cliente.table.return_value
    for metodo in ("select", "insert", "update", "eq", "order", "limit"):
        getattr(consulta, metodo).return_value = consulta
    consulta.execute.return_value.data = []
    store = ls.SupabaseListasStore(cliente)

    assert store.listar() == []
    consulta.order.assert_called_with("updated_at", desc=True)
    consulta.limit.assert_called_with(1000)
    assert store.obtener("x") is None
    consulta.eq.assert_called_with("id", "x")
    assert store.por_sheet(ID) is None
    consulta.eq.assert_called_with("sheet_id", ID)
    assert store.actualizar("x", {"estado": "en_uso"}) is None
    enviado = consulta.update.call_args[0][0]
    assert enviado["estado"] == "en_uso" and enviado["updated_at"]
    cliente.table.assert_called_with("listas_sheets")


def test_obtener_store_sin_configuracion():
    with pytest.raises(ls.ListasConfigError, match="SUPABASE_URL"):
        ls.obtener_store()
