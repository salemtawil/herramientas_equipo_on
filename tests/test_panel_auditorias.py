"""Panel de auditorías: versiones del manual, criterio compartido y uso del manual en CSAT."""

import io

import pytest

import tools.auditoria_csat as csat
import tools.panel_auditorias as panel
from app import app
from utils import auditoria_criterios_equipo as equipo
from utils import auditoria_chats_motor as motor
from utils.auditoria_chats_manual import codigos_faltantes, version_activa
from utils.auditoria_chats_rubrica import PAUTA_VERSION_QA, construir_mensajes_evaluacion
from utils.auditoria_chats_store import MemoriaAuditoriaStore
from utils.auditoria_csat_criterios import construir_instrucciones

SECCIONES = [{"codigo": "1.1.1", "titulo": "Atención por chat", "texto": "Saludar.", "orden": 0},
             {"codigo": "1.6.2", "titulo": "El sistema no rechaza ofertas", "texto": "Validar perfil.", "orden": 1}]


@pytest.fixture
def store(monkeypatch):
    store = MemoriaAuditoriaStore()
    monkeypatch.setattr(panel, "obtener_store", lambda: store)
    monkeypatch.setattr(panel, "_periodos_csat", lambda: ([], ""))
    app.config["TESTING"] = True
    return store


def _cargar(store, version, activar=False):
    store.guardar_manual(version, SECCIONES)
    store.registrar_version_manual(version, f"manual-{version}.pdf", len(SECCIONES), 20)
    if activar:
        store.activar_version_manual(version)


def test_version_activa_y_respaldo(store, monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    assert version_activa(store) == "3.0"
    _cargar(store, "3.1", activar=True)
    assert version_activa(store) == "3.1"
    _cargar(store, "3.2", activar=True)
    assert store.version_manual_activa() == "3.2"
    assert [v["activo"] for v in store.listar_versiones_manual() if v["version"] == "3.1"] == [False]


def test_crear_lote_usa_la_version_activa(store):
    _cargar(store, "3.1", activar=True)
    lote = motor.crear_lote(store, since=__import__("datetime").date(2026, 11, 1), until=__import__("datetime").date(2026, 11, 2),
                            alcance="todos", detalle={}, chats_por_agente=1, agentes=[], config_ia={},
                            pauta_version=PAUTA_VERSION_QA)
    assert lote["alcance_detalle"]["manual_version"] == "3.1"


def test_panel_muestra_versiones_y_faltantes(store):
    _cargar(store, "3.1", activar=True)
    html = app.test_client().get("/auditorias/").get_data(as_text=True)
    assert "Panel de auditorías" in html and "3.1" in html and "Activo" in html
    assert "Faltan" in html  # el manual de prueba no trae todas las secciones
    assert equipo.TIEMPOS[0] in html


def test_subir_pdf_queda_como_borrador(store, monkeypatch):
    monkeypatch.setattr(panel, "secciones_desde_archivo", lambda nombre, contenido: SECCIONES)
    datos = {"version": "4.0", "manual": (io.BytesIO(b"%PDF-1.4"), "manual.pdf")}
    respuesta = app.test_client().post("/auditorias/manual", data=datos, content_type="multipart/form-data",
                                       follow_redirects=True)
    assert "guardado como borrador" in respuesta.get_data(as_text=True)
    assert store.version_manual_activa() is None
    assert [v["version"] for v in store.listar_versiones_manual()] == ["4.0"]
    assert len(store.indice_manual("4.0")) == 2

    repetido = app.test_client().post("/auditorias/manual", content_type="multipart/form-data", follow_redirects=True,
                                      data={"version": "4.0", "manual": (io.BytesIO(b"%PDF"), "m.pdf")})
    assert "ya existe" in repetido.get_data(as_text=True)


def test_subir_rechaza_no_pdf_y_version_invalida(store):
    cliente = app.test_client()
    r = cliente.post("/auditorias/manual", content_type="multipart/form-data", follow_redirects=True,
                     data={"version": "4.0", "manual": (io.BytesIO(b"x"), "manual.docx")})
    assert "tiene que ser PDF, TXT o Markdown" in r.get_data(as_text=True)
    r = cliente.post("/auditorias/manual", content_type="multipart/form-data", follow_redirects=True,
                     data={"version": "../x", "manual": (io.BytesIO(b"x"), "m.pdf")})
    assert "versión válida" in r.get_data(as_text=True)


def test_activar_y_borrar(store):
    _cargar(store, "3.0", activar=True)
    _cargar(store, "3.1")
    cliente = app.test_client()
    r = cliente.post("/auditorias/manual/3.0/borrar", follow_redirects=True)
    assert "No se puede borrar el manual activo" in r.get_data(as_text=True)

    cliente.post("/auditorias/manual/3.1/activar")
    assert store.version_manual_activa() == "3.1"

    r = cliente.post("/auditorias/manual/3.0/borrar", follow_redirects=True)
    assert "borrado" in r.get_data(as_text=True)
    assert not store.indice_manual("3.0")


def test_no_borra_version_de_lote_en_curso(store):
    _cargar(store, "3.0")
    _cargar(store, "3.1", activar=True)
    store.crear_lote({"estado": "auditando", "alcance_detalle": {"manual_version": "3.0"}})
    r = app.test_client().post("/auditorias/manual/3.0/borrar", follow_redirects=True)
    assert "lotes de chats en curso" in r.get_data(as_text=True)
    assert store.indice_manual("3.0")


def test_panel_explica_que_lote_bloquea_el_borrado(store):
    _cargar(store, "3.0")
    _cargar(store, "3.1", activar=True)
    store.crear_lote({"etiqueta": "Lote viejo", "estado": "con_errores", "alcance_detalle": {"manual_version": "3.0"}})
    html = app.test_client().get("/auditorias/").get_data(as_text=True)
    assert "lo usa 1 lote" in html and "Lote viejo</a> (Completado con errores)" in html
    assert "reintentes sus errores o lo borres" in html
    assert 'action="/auditorias/manual/3.0/borrar"' not in html


def test_codigos_faltantes_considera_subsecciones():
    assert codigos_faltantes(["1.7.1", "1.7.2"], ["1.7", "1.8"]) == ["1.8"]


def test_secciones_csat_por_palabras_clave():
    codigos = equipo.secciones_csat(["No me aparecen los rechazados", "tengo un captcha"])
    assert codigos[:3] == equipo.SECCIONES_CSAT_GENERALES
    assert {"1.6.2", "1.6.4", "1.1.6", "1.6.3"} <= set(codigos)
    assert "1.7.1" not in codigos


def test_qa_y_csat_comparten_criterios_del_equipo():
    texto_equipo = equipo.texto_criterios_equipo()
    qa = construir_mensajes_evaluacion(transcripcion="", agente_nombre="A", canal="", clasificacion={},
                                       secciones=[], metricas={}, periodo={})[0]["content"]
    assert texto_equipo in qa and texto_equipo in construir_instrucciones()
    assert f"{equipo.PRIMERA_RESPUESTA_SEG} segundos" in qa


def test_csat_recibe_secciones_del_manual(monkeypatch):
    store = MemoriaAuditoriaStore()
    _cargar(store, "3.1", activar=True)
    monkeypatch.setattr(csat, "obtener_store_manual", lambda: store)
    fila = {"comentario": "no veo los rechazados", "transcripcion_conversacion": ""}
    secciones, version = csat.secciones_manual_para_lote({"prueba": False}, [fila])
    assert version == "3.1" and [s["codigo"] for s in secciones] == ["1.1.1", "1.6.2"]
    assert "Validar perfil." in csat.construir_payload_lote_auditoria_ia([], secciones)

    assert csat.secciones_manual_para_lote({"prueba": True}, [fila]) == ([], "")


# --- Gráficos del dashboard ---------------------------------------------------

from utils import panel_auditorias_graficos as graficos  # noqa: E402


def _chat(n, qa, estado, fecha, agente="A"):
    return {"id": str(n), "agente_id": agente, "agente_nombre": agente, "estado": "auditado", "ia_qa": qa,
            "ia_estado": estado, "conversacion_fecha": fecha}


def test_kpis_y_semanas_de_chats():
    chats = [_chat(1, 90, "aprobado", "2026-11-17T15:00:00+00:00"),
             _chat(2, 70, "necesita_mejorar", "2026-11-18T15:00:00+00:00", "B"),
             _chat(3, 60, "no_aprobado", "2026-11-25T15:00:00+00:00"),
             dict(_chat(4, 99, "aprobado", "2026-11-25T15:00:00+00:00"), estado="descartado")]
    datos = graficos.construir_dashboard(chats, [], "America/Caracas")
    assert datos["kpis"]["chats"] == 3 and datos["kpis"]["qa_media"] == 73.3
    assert datos["kpis"]["pct_aprobados"] == 33.3
    assert [s["valor"] for s in datos["semanas"]] == [80.0, 60.0]
    assert [a["nombre"] for a in datos["agentes"]] == ["A", "B"]
    linea = datos["grafico_qa"]["lineas"][0]
    assert len(linea["puntos"]) == 2 and linea["trazo"].startswith("M")
    assert datos["grafico_csat"] is None


def test_periodos_csat_ordenados_y_segmentos():
    periodos = [{"fecha_inicio": "2026-11-23", "fecha_fin": "2026-11-29", "csat_real": 88, "csat_ajustado": 92,
                 "negativos_total": 10, "negativos_excluidos": 4, "negativos_pendientes": 1},
                {"fecha_inicio": "2026-11-16", "fecha_fin": "2026-11-22", "csat_real": "85.5", "csat_ajustado": None,
                 "negativos_total": 5, "negativos_excluidos": 0, "negativos_pendientes": 0}]
    filas = graficos.periodos_csat(periodos)
    assert [f["etiqueta"] for f in filas] == ["16/11", "23/11"]
    assert filas[1]["cuentan"] == 5
    assert [s["clave"] for s in filas[1]["segmentos"]] == ["cuentan", "excluidos", "pendientes"]
    assert filas[1]["segmentos"][0]["ancho"] == 50.0
    g = graficos.grafico_lineas([f["etiqueta"] for f in filas],
                                [{"clave": "real", "nombre": "R", "valores": [f["csat_real"] for f in filas]},
                                 {"clave": "aj", "nombre": "A", "valores": [f["csat_ajustado"] for f in filas]}])
    assert [len(l["puntos"]) for l in g["lineas"]] == [2, 1]


def test_etiquetas_finales_no_se_enciman():
    g = graficos.grafico_lineas(["a", "b"], [{"clave": "x", "nombre": "X", "valores": [80, 90]},
                                             {"clave": "y", "nombre": "Y", "valores": [80, 89.5]}])
    a, b = (l["ultimo"]["y_texto"] for l in g["lineas"])
    assert abs(a - b) >= 16


def test_panel_dibuja_graficos(store, monkeypatch):
    store.chats["1"] = _chat(1, 88, "aprobado", "2026-11-25T15:00:00+00:00")
    monkeypatch.setattr(panel, "_chats_recientes", lambda s: list(s.chats.values()))
    html = app.test_client().get("/auditorias/").get_data(as_text=True)
    assert "Nota promedio por semana" in html and "pa-svg__linea" in html and "panel_auditorias.js" in html


# --- Manual en TXT o Markdown ------------------------------------------------

from utils.auditoria_chats_manual import cortar_manual_texto, secciones_desde_archivo  # noqa: E402

MANUAL_TXT = """Manual de Procesos
ÍNDICE
1.1.1 Atención por chat ........ 3
1.1.2 Solicitud de llamada 4
4.3 Política de reembolso 20

1. Departamento de Customer Service
1.1.1 Atención por chat
Objetivo: responder rápido.

| Paso | Tiempo | Acción |
|---|---|---|
| 1 | 5 min | Seguimiento |
1.5 horas no es un título
1.1.2 Solicitud de llamada
Pedir el número.
2. Departamento de Ventas
2.1 Ventas
Texto de ventas
4.3 Política de reembolso
No hay reembolsos.
5. Recursos Audiovisuales
Fotos
"""


def test_cortar_texto_salta_indice_y_conserva_tablas():
    secciones = cortar_manual_texto(MANUAL_TXT)
    assert [s["codigo"] for s in secciones] == ["1.1.1", "1.1.2", "4.3"]
    primera = secciones[0]
    assert primera["titulo"] == "Atención por chat"
    assert "| 1 | 5 min | Seguimiento |" in primera["texto"] and "\n" in primera["texto"]
    assert "Ventas" not in secciones[1]["texto"] and secciones[2]["texto"] == "No hay reembolsos."
    assert [s["orden"] for s in secciones] == [0, 1, 2]


def test_cortar_markdown_usa_solo_titulos_con_numeral():
    md = "# Manual\n## 1.1 Principios\n### 1.1.1 Atención por chat\n1.2 Esto es texto\n### 1.1.2 Llamada\nOtro\n"
    secciones = cortar_manual_texto(md)
    assert [s["codigo"] for s in secciones] == ["1.1", "1.1.1", "1.1.2"]
    assert secciones[1]["texto"] == "1.2 Esto es texto"


def test_cortar_texto_ignora_numeros_fuera_de_orden():
    secciones = cortar_manual_texto("1.6.1 Bajo rendimiento\nTexto\n1.5 Horas de espera\nMás texto\n1.6.2 Sin rechazos\nFin")
    assert [s["codigo"] for s in secciones] == ["1.6.1", "1.6.2"]
    assert "1.5 Horas de espera" in secciones[0]["texto"]


def test_secciones_desde_archivo_decodifica_y_valida_formato():
    assert secciones_desde_archivo("m.txt", "1.1.1 Atención\nHola".encode("cp1252"))[0]["titulo"] == "Atención"
    assert secciones_desde_archivo("m.md", "﻿1.1.1 Atención\nHola".encode("utf-8"))[0]["codigo"] == "1.1.1"
    with pytest.raises(ValueError):
        secciones_desde_archivo("m.docx", b"x")


def test_subir_txt_real_queda_como_borrador(store):
    datos = {"version": "3.1", "manual": (io.BytesIO(MANUAL_TXT.encode("utf-8")), "manual.txt")}
    r = app.test_client().post("/auditorias/manual", data=datos, content_type="multipart/form-data",
                               follow_redirects=True)
    assert "guardado como borrador con 3 secciones" in r.get_data(as_text=True)
    assert [s["codigo"] for s in store.indice_manual("3.1")] == ["1.1.1", "1.1.2", "4.3"]


def test_subir_txt_sin_secciones_explica_formato(store):
    r = app.test_client().post("/auditorias/manual", content_type="multipart/form-data", follow_redirects=True,
                               data={"version": "3.1", "manual": (io.BytesIO(b"sin titulos"), "m.md")})
    assert "1.1.1 Atención por chat" in r.get_data(as_text=True)


# --- Manual con rúbrica propia ---

from test_auditoria_pauta import MANUAL_MD  # noqa: E402

from utils import auditoria_pauta as pautas  # noqa: E402


def test_subir_y_activar_manual_con_rubrica_cambia_el_criterio(store):
    pautas._CACHE_RUBRICAS.clear()
    cliente = app.test_client()
    datos = {"version": "v9", "manual": (io.BytesIO(MANUAL_MD.encode("utf-8")), "manual.md")}
    html = cliente.post("/auditorias/manual", data=datos, content_type="multipart/form-data",
                        follow_redirects=True).get_data(as_text=True)
    assert "Trae su propia rúbrica (3 criterios, 6 verificaciones, 3 bandas, atribución para CSAT)" in html
    assert "Rúbrica propia: 3 criterios, 6 verificaciones, 3 bandas, atribución CSAT." in html
    assert "Criterio activo · manual" not in html

    html = cliente.post("/auditorias/manual/v9/activar", follow_redirects=True).get_data(as_text=True)
    assert "Criterio activo · manual v9" in html
    assert "R02</strong> Gestión" in html and "V3 Respeta autorizaciones." in html
    assert "Excelente: desde 90" in html and "no llega a 75%" in html
    assert "No fue culpa del agente → se excluye del CSAT del agente" in html


def test_kpis_usan_la_pauta_de_cada_lote():
    rubrica = pautas.rubrica_desde_secciones(
        pautas_secciones(), "v9"
    )
    manual = pautas.pauta_desde_rubrica(rubrica)
    chats = [dict(_chat(1, 96.0, "excelente", "2026-11-10T12:00:00+00:00"), batch_id="L2"),
             dict(_chat(2, 75.0, "en_desarrollo", "2026-11-10T12:00:00+00:00"), batch_id="L2"),
             dict(_chat(3, 90.0, "aprobado", "2026-11-10T12:00:00+00:00"), batch_id="L1")]
    k = graficos.kpis_chats(chats, {"L2": manual})
    assert k["pct_aprobados"] == 66.7
    assert [(e["etiqueta"], e["clave"], e["valor"]) for e in k["estados"]] == [
        ("Excelente", "aprobado", 1), ("APROBADO", "aprobado", 1), ("En desarrollo", "necesita_mejorar", 1)
    ]


def pautas_secciones():
    from utils.auditoria_chats_manual import secciones_desde_archivo

    return secciones_desde_archivo("m.md", MANUAL_MD.encode("utf-8"))


# --- Incidencias del sistema ---------------------------------------------------------------------------------------

INCIDENCIA = {"fecha_inicio": "2099-12-03", "hora_inicio": "10:00", "fecha_fin": "", "hora_fin": "14:00",
              "sistema": "He llegado", "descripcion": "No se podía marcar la llegada."}


def test_panel_lista_incidencias(store):
    html = app.test_client().get("/auditorias/").get_data(as_text=True)
    assert "Incidencias del sistema" in html and "No hay incidencias registradas en los últimos 60 días." in html
    store.crear_incidencia({**INCIDENCIA, "fecha_fin": "2099-12-03"})
    html = app.test_client().get("/auditorias/").get_data(as_text=True)
    assert "He llegado (03/12, 10:00–14:00)" in html and "No se podía marcar la llegada." in html
    assert "no autorizan al agente a confirmar la falla" in html


def test_crear_incidencia_desde_panel(store):
    r = app.test_client().post("/auditorias/incidencias", data=INCIDENCIA, follow_redirects=True)
    assert "Incidencia registrada." in r.get_data(as_text=True)
    [fila] = store.listar_incidencias("2000-01-01")
    assert fila["fecha_fin"] == "2099-12-03" and fila["sistema"] == "He llegado"


def test_crear_incidencia_invalida_no_guarda(store):
    r = app.test_client().post("/auditorias/incidencias", data={**INCIDENCIA, "fecha_fin": "2099-12-01"},
                               follow_redirects=True)
    assert "La fecha de fin no puede ser anterior al inicio." in r.get_data(as_text=True)
    assert store.listar_incidencias("2000-01-01") == []


def test_borrar_incidencia(store):
    fila = store.crear_incidencia({**INCIDENCIA, "fecha_fin": "2099-12-03"})
    r = app.test_client().post(f"/auditorias/incidencias/{fila['id']}/borrar", follow_redirects=True)
    assert "Incidencia borrada." in r.get_data(as_text=True)
    assert store.listar_incidencias("2000-01-01") == []


def test_panel_cuenta_solo_la_auditoria_csat_oficial(monkeypatch):
    from datetime import date as _date

    from utils.auditoria_csat_store import MemoriaCsatStore

    memoria = MemoriaCsatStore()
    oficial = memoria.guardar_periodo("semana_pasada", _date(2026, 11, 16), _date(2026, 11, 22), {"csat_real": 80.0})
    memoria.guardar_periodo("semana_pasada", _date(2026, 11, 16), _date(2026, 11, 22), {"csat_real": 95.0})
    monkeypatch.setattr(panel, "obtener_store_csat", lambda: memoria)
    periodos, aviso = panel._periodos_csat()
    assert aviso == "" and [p["id"] for p in periodos] == [oficial["id"]]
