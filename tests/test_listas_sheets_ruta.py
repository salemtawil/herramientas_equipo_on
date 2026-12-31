import pytest

from app import app
from utils import listas_sheets as ls

ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abc"
OTRO_ID = "2ZyXwVuTsRqPoNmLkJiHgFeDcBa9876543210"
LINK = f"https://docs.google.com/spreadsheets/d/{ID}/edit"
OTRO_LINK = f"https://docs.google.com/spreadsheets/d/{OTRO_ID}/edit"
CHIP = 'is-muted">Olvidada</span>'


@pytest.fixture
def store(monkeypatch):
    store = ls.MemoriaListasStore()
    monkeypatch.setattr(ls, "obtener_store", lambda: store)
    return store


@pytest.fixture
def cliente():
    return app.test_client()


def _crear(store, **cambios):
    form = {"link": LINK, "nombre": "Lista Sur", "responsable": "Ana", "nota": "", "estado": "pendiente"}
    form.update(cambios)
    return store.crear(ls.validar_lista(form))


def _post(cliente, **datos):
    form = {"link": LINK, "nombre": "Lista Sur", "responsable": "Ana", "nota": "", "estado": "pendiente"}
    form.update(datos)
    return cliente.post("/listas-sheets/guardar", data=form)


def _html(respuesta):
    return respuesta.get_data(as_text=True)


def test_vacio_muestra_formulario_y_aviso_publico(store, cliente):
    html = _html(cliente.get("/listas-sheets"))
    assert "Agregar lista" in html
    assert "Todavía no hay listas" in html
    assert "Esta página es pública" in html


def test_crear_redirige_conservando_filtros(store, cliente):
    respuesta = _post(cliente, link=f"  {LINK}?usp=sharing ", f_q="sur", f_estado="todas")
    assert respuesta.status_code == 302
    assert respuesta.headers["Location"].endswith("/listas-sheets?q=sur&estado=todas")
    (fila,) = store.filas.values()
    assert fila["url"] == LINK
    html = _html(cliente.get(respuesta.headers["Location"]))
    assert "Lista «Lista Sur» guardada." in html
    assert f'href="{LINK}" target="_blank" rel="noopener noreferrer"' in html
    assert f'data-copiar="{LINK}"' in html
    assert "hoy" in html


@pytest.mark.parametrize("link", ["javascript:alert(1)", "https://docs.google.com.evil.com/spreadsheets/d/" + ID])
def test_link_invalido_no_pierde_lo_escrito(store, cliente, link):
    respuesta = _post(cliente, link=link, nombre="Mi nombre", nota="Mi nota")
    html = _html(respuesta)
    assert respuesta.status_code == 400
    assert "Pega el link de un Google Sheet" in html
    assert f'value="{link}"' in html and 'value="Mi nombre"' in html and ">Mi nota</textarea>" in html
    assert not store.filas


def test_duplicado_dice_nombre_y_estado(store, cliente):
    _crear(store, estado="en_uso")
    respuesta = _post(cliente, link=f"{LINK}#gid=9", nombre="Repetida")
    assert respuesta.status_code == 400
    assert "Ese Sheet ya está guardado como «Lista Sur» (En uso)." in _html(respuesta)
    assert len(store.filas) == 1


def test_editar(store, cliente):
    fila = _crear(store)
    otra = _crear(store, link=OTRO_LINK, nombre="Otra")
    html = _html(cliente.get(f"/listas-sheets?editar={fila['id']}&q=sur"))
    assert "Editar lista" in html and "Cancelar" in html and f'value="{LINK}"' in html
    assert f'name="id" value="{fila["id"]}"' in html

    assert _post(cliente, id=fila["id"], nombre="Sur 2").status_code == 302
    assert store.filas[fila["id"]]["nombre"] == "Sur 2"
    assert len(store.filas) == 2

    respuesta = _post(cliente, id=otra["id"])
    assert respuesta.status_code == 400
    assert "ya está guardado como «Sur 2» (Pendiente)." in _html(respuesta)
    assert "Editar lista" in _html(respuesta)
    assert store.filas[otra["id"]]["url"] == OTRO_LINK


def test_cambiar_estado_conserva_filtros(store, cliente):
    fila = _crear(store)
    respuesta = cliente.post("/listas-sheets/estado",
                             data={"id": fila["id"], "estado": "terminada", "f_q": "sur", "f_estado": "pendiente"})
    assert respuesta.status_code == 302
    assert respuesta.headers["Location"].endswith("/listas-sheets?q=sur&estado=pendiente")
    assert store.filas[fila["id"]]["estado"] == "terminada"

    respuesta = cliente.post("/listas-sheets/estado", data={"id": fila["id"], "estado": "borrada"},
                             follow_redirects=True)
    assert "Elige un estado válido." in _html(respuesta)
    assert store.filas[fila["id"]]["estado"] == "terminada"


def test_filtros_y_busqueda(store, cliente):
    _crear(store, nombre="Región Sur")
    _crear(store, link=OTRO_LINK, nombre="Vieja", estado="archivada")

    html = _html(cliente.get("/listas-sheets"))
    assert "Región Sur" in html and "Vieja" not in html
    html = _html(cliente.get("/listas-sheets?estado=archivada"))
    assert "Vieja" in html and "Región Sur" not in html
    html = _html(cliente.get("/listas-sheets?estado=inventado"))
    assert "Región Sur" in html and "Vieja" not in html
    html = _html(cliente.get("/listas-sheets?q=region&estado=todas"))
    assert "Región Sur" in html and "Vieja" not in html
    assert "Ninguna lista coincide" in _html(cliente.get("/listas-sheets?q=nada"))


def test_marca_las_olvidadas(store, cliente):
    fila = _crear(store)
    assert CHIP not in _html(cliente.get("/listas-sheets"))
    store.filas[fila["id"]]["updated_at"] = "2020-01-01T00:00:00+00:00"
    assert CHIP in _html(cliente.get("/listas-sheets"))


def test_el_html_sale_escapado(store, cliente):
    _crear(store, nombre="<script>alert(1)</script>", nota='"><img src=x>')
    html = _html(cliente.get("/listas-sheets"))
    assert "<script>alert(1)</script>" not in html and "<img src=x>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


@pytest.mark.parametrize("ruta", ["/listas-sheets", "/listas-sheets/guardar", "/listas-sheets/estado"])
def test_sin_supabase_avisa_sin_formulario_ni_tabla(cliente, ruta):
    respuesta = cliente.get(ruta) if ruta == "/listas-sheets" else cliente.post(ruta, data={"link": LINK})
    html = _html(respuesta)
    assert respuesta.status_code == 200
    assert "Configura SUPABASE_URL" in html
    assert 'name="link"' not in html and "<table" not in html


class _StoreRoto(ls.MemoriaListasStore):
    def __init__(self, *metodos):
        super().__init__()

        def falla(*args, **kwargs):
            raise ls.ListasError("No se pudo consultar Supabase. Inténtalo de nuevo en un momento.")

        for metodo in metodos:
            setattr(self, metodo, falla)


def test_si_no_se_puede_listar_solo_avisa(monkeypatch, cliente):
    monkeypatch.setattr(ls, "obtener_store", lambda: _StoreRoto("listar"))
    respuesta = cliente.get("/listas-sheets")
    html = _html(respuesta)
    assert respuesta.status_code == 200
    assert "No se pudo consultar Supabase" in html
    assert 'name="link"' not in html and "<table" not in html


def test_si_falla_al_guardar_avisa_y_conserva_lo_escrito(monkeypatch, cliente):
    monkeypatch.setattr(ls, "obtener_store", lambda: _StoreRoto("crear", "actualizar"))
    respuesta = _post(cliente, nombre="Mi nombre")
    html = _html(respuesta)
    assert respuesta.status_code == 200
    assert "No se pudo consultar Supabase" in html and 'value="Mi nombre"' in html

    respuesta = cliente.post("/listas-sheets/estado",
                             data={"id": "11111111-1111-1111-1111-111111111111", "estado": "en_uso"},
                             follow_redirects=True)
    assert respuesta.status_code == 200
    assert "No se pudo consultar Supabase" in _html(respuesta)


def test_id_invalido_no_consulta_el_store(monkeypatch, cliente):
    store = _StoreRoto("obtener", "actualizar")
    monkeypatch.setattr(ls, "obtener_store", lambda: store)
    aviso = "Esa lista ya no existe."
    assert aviso in _html(cliente.get("/listas-sheets?editar=abc"))
    assert aviso in _html(_post_siguiendo(cliente, "/listas-sheets/guardar", id="abc", link=LINK))
    assert aviso in _html(_post_siguiendo(cliente, "/listas-sheets/estado", id="abc", estado="en_uso"))


def _post_siguiendo(cliente, ruta, **datos):
    return cliente.post(ruta, data=datos, follow_redirects=True)


def test_id_inexistente(store, cliente):
    falso = "11111111-1111-1111-1111-111111111111"
    aviso = "Esa lista ya no existe."
    assert aviso in _html(cliente.get(f"/listas-sheets?editar={falso}"))
    datos = {"link": LINK, "nombre": "X", "estado": "pendiente", "id": falso}
    assert aviso in _html(_post_siguiendo(cliente, "/listas-sheets/guardar", **datos))
    assert aviso in _html(_post_siguiendo(cliente, "/listas-sheets/estado", id=falso, estado="en_uso"))
    assert not store.filas


def test_aparece_en_la_navegacion(store, cliente):
    html = _html(cliente.get("/listas-sheets"))
    assert 'href="/listas-sheets" title="Listas en Sheets"' in html
    assert "Listas en Sheets" in _html(cliente.get("/"))
