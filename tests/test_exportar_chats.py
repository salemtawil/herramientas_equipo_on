from datetime import date, datetime
from zoneinfo import ZoneInfo

from utils import exportar_chats

TZ = "America/Caracas"
# 10/11/2026 09:00 en Caracas (UTC-4)
TS = int(datetime(2026, 11, 10, 9, 0, tzinfo=ZoneInfo(TZ)).timestamp())


def _conversacion(cid, ts=TS, agente=(5, "Ana Pérez"), inbox=7):
    meta = {"sender": {"id": 99, "name": "Cliente Secreto", "phone_number": "+584121234567"}}
    if agente:
        meta["assignee"] = {"id": agente[0], "name": agente[1]}
    return {"id": cid, "created_at": ts, "inbox_id": inbox, "status": "resolved", "labels": ["pausa"], "meta": meta}


def _mensajes():
    return [
        {"id": 1, "message_type": 0, "content": "Hola, mi correo es a@b.com y mi número 04121234567", "created_at": TS},
        {"id": 2, "message_type": 1, "content": "Buenos días", "created_at": TS + 60, "sender": {"id": 5, "name": "Ana Pérez"}},
        {"id": 3, "message_type": 1, "private": True, "content": "Código PMF-AAA-111", "created_at": TS + 90,
         "sender": {"id": 5, "name": "Ana Pérez"}},
        {"id": 4, "message_type": 2, "content": "Conversación resuelta por Ana Pérez", "created_at": TS + 120},
    ]


class ChatwootFalso:
    def __init__(self, conversaciones):
        self.conversaciones = conversaciones
        self.paginas = []
        self.lecturas = []

    def conversaciones_en_rango(self, since, until, page=1, inbox_ids=None):
        self.paginas.append((since, until, page, inbox_ids))
        return self.conversaciones[(page - 1) * 2 : page * 2]

    def mensajes_de_conversacion(self, conversation_id, max_paginas=5):
        self.lecturas.append(conversation_id)
        return _mensajes()

    def listar_bandejas(self):
        return [{"id": 7, "name": "WhatsApp"}]


def test_chat_markdown_anonimiza_y_trae_notas_y_eventos():
    texto = exportar_chats.chat_markdown(_conversacion(123), _mensajes(), TZ, {7: "WhatsApp"})
    assert texto.startswith("## Chat #123\n")
    assert "- Agente asignado: Ana Pérez" in texto
    assert "- Fecha: 10/11/2026 09:00" in texto
    assert "- Bandeja: WhatsApp" in texto
    assert "- Estado: resolved" in texto and "- Etiquetas: pausa" in texto
    assert "Nota interna (Ana Pérez): Código PMF-AAA-111" in texto
    assert "Sistema: Conversación resuelta por Ana Pérez" in texto
    assert "Agente (Ana Pérez): Buenos días" in texto
    # Sin datos del cliente
    assert "a@b.com" not in texto and "04121234567" not in texto
    assert "Cliente Secreto" not in texto and "584121234567" not in texto


def test_exportar_escribe_un_archivo_por_dia_filtrando_rango_y_agente(tmp_path):
    otro_dia = TS + 86400
    chatwoot = ChatwootFalso(
        [_conversacion(1), _conversacion(2, agente=(6, "Luis")), _conversacion(3, ts=otro_dia), _conversacion(4)]
    )
    resultado = exportar_chats.exportar(
        chatwoot, date(2026, 11, 10), date(2026, 11, 10), tmp_path, TZ, agentes={5}, log=lambda *_: None
    )
    archivo = tmp_path / "chats_2026-11-10.md"
    assert resultado == {"dias": 1, "chats": 2, "omitidos": 0, "fallidos": []}
    texto = archivo.read_text(encoding="utf-8")
    assert "## Chat #1" in texto and "## Chat #4" in texto
    assert "## Chat #2" not in texto and "## Chat #3" not in texto
    assert "Datos anonimizados" in texto.split("## Chat")[0]
    assert sorted(chatwoot.lecturas) == [1, 4]


def test_exportar_retoma_sin_repetir_dias_ya_escritos(tmp_path):
    (tmp_path / "chats_2026-11-10.md").write_text("ya estaba", encoding="utf-8")
    chatwoot = ChatwootFalso([_conversacion(1), _conversacion(5, ts=TS + 86400)])
    resultado = exportar_chats.exportar(
        chatwoot, date(2026, 11, 10), date(2026, 11, 11), tmp_path, TZ, log=lambda *_: None
    )
    assert (tmp_path / "chats_2026-11-10.md").read_text(encoding="utf-8") == "ya estaba"
    assert resultado["omitidos"] == 1 and resultado["dias"] == 1
    assert chatwoot.lecturas == [5]
    assert not list(tmp_path.glob("*.tmp"))


def test_un_dia_que_falla_queda_pendiente_y_sigue_con_los_demas(tmp_path, monkeypatch):
    monkeypatch.setattr(exportar_chats, "ESPERAS_REINTENTO", (0, 0, 0))
    chatwoot = ChatwootFalso([_conversacion(1), _conversacion(5, ts=TS + 86400)])
    leer = chatwoot.mensajes_de_conversacion

    def falla_el_primero(cid, max_paginas=5):
        if cid == 1:
            raise RuntimeError("Chatwoot respondio 502")
        return leer(cid)

    chatwoot.mensajes_de_conversacion = falla_el_primero
    resultado = exportar_chats.exportar(
        chatwoot, date(2026, 11, 10), date(2026, 11, 11), tmp_path, TZ, log=lambda *_: None
    )
    assert resultado["fallidos"] == ["2026-11-10"] and resultado["dias"] == 1
    assert not (tmp_path / "chats_2026-11-10.md").exists()
    assert (tmp_path / "chats_2026-11-11.md").exists()


def test_lista_las_conversaciones_una_vez_por_tramo_y_no_por_dia(tmp_path):
    chatwoot = ChatwootFalso([_conversacion(1), _conversacion(5, ts=TS + 86400), _conversacion(6, ts=TS + 2 * 86400)])
    resultado = exportar_chats.exportar(
        chatwoot, date(2026, 11, 10), date(2026, 11, 12), tmp_path, TZ, hilos=3, log=lambda *_: None
    )
    assert resultado["dias"] == 3 and resultado["chats"] == 3
    assert len({(since, until) for since, until, _, _ in chatwoot.paginas}) == 1
    assert sorted(chatwoot.lecturas) == [1, 5, 6]


def test_avisa_el_avance_mientras_lista_paginas(tmp_path, monkeypatch):
    monkeypatch.setattr(exportar_chats, "AVISO_CADA_PAGINAS", 1)
    mensajes = []
    chatwoot = ChatwootFalso([_conversacion(1), _conversacion(2), _conversacion(3)])
    exportar_chats.exportar(chatwoot, date(2026, 11, 10), date(2026, 11, 10), tmp_path, TZ, log=mensajes.append)
    assert any("página 2" in m and "3 chats leídos" in m for m in mensajes)


def test_reintenta_un_chat_cuando_chatwoot_corta_la_conexion(tmp_path, monkeypatch):
    monkeypatch.setattr(exportar_chats, "ESPERAS_REINTENTO", (0, 0, 0))
    chatwoot = ChatwootFalso([_conversacion(1)])
    leer = chatwoot.mensajes_de_conversacion
    fallos = []

    def corta_dos_veces(cid, max_paginas=5):
        if len(fallos) < 2:
            fallos.append(cid)
            raise ConnectionError("timed out")
        return leer(cid)

    chatwoot.mensajes_de_conversacion = corta_dos_veces
    resultado = exportar_chats.exportar(chatwoot, date(2026, 11, 10), date(2026, 11, 10), tmp_path, TZ, log=lambda *_: None)
    assert resultado["dias"] == 1 and resultado["fallidos"] == []
    assert len(fallos) == 2
