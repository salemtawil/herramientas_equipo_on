from utils import auditoria_chats_resumen as resumen


def _chat(conv, qa, **ia):
    return {
        "id": f"uuid-{conv}", "conversation_id": conv, "estado": "auditado", "ia_qa": qa,
        "ia_resultado": dict({"qa": qa, "estado": "solida", "cumplimientos": [], "incumplimientos": [],
                              "recomendaciones": [], "resumen": ""}, **ia),
    }


def test_mensajes_del_resumen_ponen_primero_los_chats_mas_bajos():
    chats = [
        _chat(101, 100, cumplimientos=["Saluda y contextualiza"]),
        _chat(102, 62, incumplimientos=["No validó la identidad"], recomendaciones=["Validar la identidad"]),
    ]
    mensajes = resumen.construir_mensajes_resumen_chats("Ana Pérez", chats, nota_media=81)
    usuario = mensajes[1]["content"]
    assert "Ana Pérez" in usuario and "Nota media: 81" in usuario
    assert usuario.index("#102") < usuario.index("#101")
    assert "No validó la identidad" in usuario and "Saluda y contextualiza" in usuario
    assert "puntos_fuertes" in mensajes[0]["content"] and "recomendaciones" in mensajes[0]["content"]


def test_mensajes_del_resumen_respetan_el_tope_de_texto(monkeypatch):
    monkeypatch.setattr(resumen, "MAX_TEXTO", 300)
    chats = [_chat(100 + i, 50 + i, incumplimientos=["x" * 120]) for i in range(10)]
    usuario = resumen.construir_mensajes_resumen_chats("Ana", chats, nota_media=55)[1]["content"]
    assert "#100" in usuario and "#109" not in usuario


def test_validar_resumen_limita_puntos_y_filtra_chats_desconocidos():
    refs = {101: {"id": "uuid-101", "conversation_id": 101}, 102: {"id": "uuid-102", "conversation_id": 102}}
    data = {
        "resumen": "  Atiende con cordialidad pero   omite validaciones. ",
        "puntos_fuertes": [{"texto": "Saluda", "chats": [101, "#999"]}, "Es cordial"],
        "areas_mejora": [{"texto": f"Mejora {i}", "chats": ["#102"]} for i in range(6)],
        "recomendaciones": [{"texto": "Validar identidad", "chats": [102, 102]}, {"texto": " "}],
    }
    salida = resumen.validar_resumen_chats(data, refs)
    assert salida["resumen"] == "Atiende con cordialidad pero omite validaciones."
    assert salida["puntos_fuertes"] == [
        {"texto": "Saluda", "chats": [refs[101]]}, {"texto": "Es cordial", "chats": []}
    ]
    assert len(salida["areas_mejora"]) == resumen.MAX_PUNTOS
    assert salida["recomendaciones"] == [{"texto": "Validar identidad", "chats": [refs[102]]}]


def test_validar_resumen_sin_contenido_falla():
    import pytest

    with pytest.raises(ValueError):
        resumen.validar_resumen_chats({"resumen": "", "puntos_fuertes": []}, {})
