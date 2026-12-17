"""Pauta leída del manual activo: rúbrica, cálculo, secciones para la IA y uso en CSAT."""

import pytest

from utils import auditoria_pauta as pautas
from utils.auditoria_chats_manual import secciones_desde_archivo
from utils.auditoria_chats_store import MemoriaAuditoriaStore
from utils.auditoria_csat_criterios import SeccionesManual, construir_instrucciones

MANUAL_MD = """# Manual de prueba

## 1 Alcance
Texto del alcance.

### 1.2 Decisiones confirmadas para esta versión
D01 una omisión técnica demostrada se descuenta.

## 4 Reglas para auditar chats
Reglas generales de chat.

### 4.2 Tiempos y atribución
Primera respuesta en menos de 2 minutos.

## 5 Reglas para auditar llamadas

### 5.1 Apertura
Saludo telefónico.

## 6 Validaciones según el caso

### 6.3 CAPTCHA
Validar el captcha.

## 7 Rúbricas de chat y llamada

| Código | Criterio | Chat | Llamada |
| R01 | Apertura | 20% | 10% |
| R02 | Gestión | 50% | 60% |
| R03 | Cierre | 30% | 30% |
| TOTAL | Peso nominal | 100% | 100% |

### 7.1 Verificaciones y anclas por criterio

R01 Apertura

- V1 Saluda.
- V2 Se presenta.

R02 Gestión

- V1 Valida.
- V2 Resuelve.
- V3 Respeta autorizaciones.

R03 Cierre

- V1 Se despide.

## 8 Puntuación y evidencia

### 8.1 Resultados permitidos

| Estado | Valor | Regla |
| Cumple | 1 | Conducta esperada |
| Cumple parcialmente | 0.5 | Parte cumplida |
| Incumple | 0 | Omisión demostrada |
| No aplica | Sin valor | Sin oportunidad |
| No verificable | Sin valor | Falta evidencia |

### 8.2 Cálculo reproducible
Fórmulas de la nota.

### 8.3 Estado y bandas propuestas
Una nota es consolidable solo si la cobertura alcanza 75% y no falta evidencia esencial.

| Nota consolidable | Banda de calidad propuesta |
| Desde 90 hasta 100 | Excelente |
| Desde 70 y menos de 90 | En desarrollo |
| Menos de 70 | Deficiente |

### 8.4 Evidencia y doble descuento
Citar la evidencia.

## 9 Incidentes y responsabilidades

### 9.1 Atribución de una calificación negativa al agente

| Clasificación | Condición necesaria | Justificación esperada |
| No fue culpa del agente | Falla del sistema | Explicar la causa |
| Sí fue culpa del agente | Omisión del agente | Explicar la conducta |
| Dudoso | Falta información | Explicar qué falta |

## 10 Instrucciones para la IA auditora
Actúa como auditor de calidad.

### 10.2 Salida estructurada
Esquema de salida.

### 10.3 Secuencia de ejecución obligatoria
Pasos de la auditoría.

## 11 Casos de calibración
Casos de ejemplo.
"""


@pytest.fixture(autouse=True)
def _sin_cache():
    pautas._CACHE_RUBRICAS.clear()
    yield
    pautas._CACHE_RUBRICAS.clear()


def _secciones():
    return secciones_desde_archivo("manual.md", MANUAL_MD.encode("utf-8"))


def _rubrica():
    return pautas.rubrica_desde_secciones(_secciones(), "v9")


def test_cortador_conserva_capitulos_sin_departamentos():
    codigos = [s["codigo"] for s in _secciones()]
    assert codigos[:4] == ["1", "1.2", "4", "4.2"]
    assert "7" in codigos and "7.1" in codigos and "11" in codigos
    capitulo7 = next(s for s in _secciones() if s["codigo"] == "7")
    assert "| R02 | Gestión | 50% | 60% |" in capitulo7["texto"]


def test_rubrica_desde_manual():
    rubrica = _rubrica()
    assert [(c["codigo"], c["peso"], len(c["verificaciones"])) for c in rubrica["criterios"]] == [
        ("R01", 20.0, 2), ("R02", 50.0, 3), ("R03", 30.0, 1)
    ]
    assert rubrica["criterios"][1]["verificaciones"][2] == {"id": "V3", "texto": "Respeta autorizaciones."}
    assert rubrica["etiquetas_resultados"]["parcial"] == "Cumple parcialmente"
    assert rubrica["valores"] == {"cumple": 1.0, "parcial": 0.5, "no_cumple": 0.0}
    assert [(b["clave"], b["desde"]) for b in rubrica["bandas"]] == [
        ("excelente", 90.0), ("en_desarrollo", 70.0), ("deficiente", 0.0)
    ]
    assert rubrica["cobertura_minima"] == 75.0
    assert [o["decision"] for o in rubrica["atribucion"]] == ["SI", "NO", "TAL VEZ"]


def test_secciones_por_uso():
    rubrica = _rubrica()
    assert rubrica["secciones_chat"] == ["7", "7.1", "8", "8.1", "8.4", "10", "10.3", "1.2"]
    assert rubrica["secciones_reglas"] == ["4", "4.2"]
    assert rubrica["secciones_caso"] == ["6.3", "9.1"]
    assert rubrica["secciones_csat"] == ["9.1", "4.2"]
    assert pautas.codigos_para_chat(rubrica, ["6.3"]) == [
        "7", "7.1", "8", "8.1", "8.4", "10", "10.3", "1.2", "6.3", "4", "4.2"
    ]


def test_manual_sin_rubrica_devuelve_none():
    secciones = [{"codigo": "1.1.1", "titulo": "Atención", "texto": "Saludar al usuario."}]
    assert pautas.rubrica_desde_secciones(secciones, "3.0") is None


def _resultados(pauta, **cambios):
    resultados = {i["codigo"]: "cumple" for i in pauta.items}
    resultados.update({k.replace("_", "."): v for k, v in cambios.items()})
    return resultados


def test_calculo_con_la_puntuacion_del_manual():
    pauta = pautas.pauta_desde_rubrica(_rubrica())
    calculo = pauta.calcular(_resultados(pauta, R02_V1="parcial"))
    assert calculo["qa"] == 91.67 and calculo["pct_verificable"] == 100.0 and calculo["estado"] == "excelente"

    # Sin oportunidad de apertura: R01 sale del peso aplicable y se normaliza.
    calculo = pauta.calcular(_resultados(pauta, R01_V1="no_aplica", R01_V2="no_aplica", R02_V1="no_cumple"))
    assert calculo["peso_aplicable"] == 80.0 and calculo["qa"] == 79.17 and calculo["estado"] == "en_desarrollo"

    # Una verificación no aplicable reparte el peso del criterio entre las demás.
    calculo = pauta.calcular(_resultados(pauta, R01_V2="no_aplica", R01_V1="no_cumple"))
    assert calculo["qa"] == 80.0


def test_cobertura_baja_evidencia_esencial_e_incidentes():
    pauta = pautas.pauta_desde_rubrica(_rubrica())
    calculo = pauta.calcular(_resultados(pauta, R03_V1="no_verificable"))
    assert calculo["pct_verificable"] == 70.0 and calculo["qa"] == 100.0 and calculo["estado"] == "provisional"
    assert pauta.calcular(_resultados(pauta), falta_esencial=True)["estado"] == "provisional"
    confirmado = pauta.calcular(_resultados(pauta), confirmadas=1)
    assert confirmado["estado"] == "incumplimiento_grave" and confirmado["qa"] == 100.0
    todo_nv = {i["codigo"]: "no_verificable" for i in pauta.items}
    assert pauta.calcular(todo_nv)["estado"] == "sin_nota" and pauta.calcular(todo_nv)["qa"] is None


def test_pauta_estados_tonos_y_corte():
    pauta = pautas.pauta_desde_rubrica(_rubrica())
    assert pauta.es_manual and pauta.nombre == "Manual v9"
    assert pauta.estados["excelente"] == "Excelente" and pauta.estados["provisional"] == "Provisional"
    assert pauta.tono("excelente") == "bueno" and pauta.tono("deficiente") == "malo"
    assert pauta.clase("incumplimiento_grave") == "no_aprobado"
    assert pauta.corte == 90.0
    assert pautas.PAUTA_QA.corte == 85 and not pautas.PAUTA_QA.es_manual
    assert pauta.items[0] == {"codigo": "R01.V1", "etiqueta": "R01 V1 · Saluda.", "peso": 10.0, "grupo": "R01"}


def test_pauta_de_lote():
    rubrica = _rubrica()
    assert pautas.pauta_de_lote({"pauta_version": "MANUAL", "alcance_detalle": {"rubrica": rubrica}}).es_manual
    assert pautas.pauta_de_lote({"pauta_version": "QA-1.1"}) is pautas.PAUTA_QA
    assert pautas.pauta_de_lote({"pauta_version": "MANUAL"}) is pautas.PAUTA_QA


def test_mensajes_y_validacion_de_la_evaluacion():
    pauta = pautas.pauta_desde_rubrica(_rubrica())
    secciones = pautas.secciones_para_chat(pauta.rubrica, _secciones(), ["6.3"])
    mensajes = pautas.construir_mensajes_evaluacion(
        pauta=pauta, transcripcion="m1 hola", agente_nombre="Ana", canal="", clasificacion={}, secciones=secciones,
        metricas={}, periodo={},
    )
    assert "R02 Gestión (peso 50%)" in mensajes[0]["content"] and "R02.V3" in mensajes[0]["content"]
    assert "INSTRUCCIONES DE RESPUESTA" in mensajes[0]["content"]
    assert "### 6.3 CAPTCHA" in mensajes[1]["content"] and "Casos de ejemplo" not in mensajes[1]["content"]

    data = {
        "verificaciones": {"r01.v1": {"resultado": "cumple", "evidencias": ["1"]}, "R01.V2": "no aplica",
                           "R02.V1": {"resultado": "parcial"}, "R02.V2": {"resultado": "incumple"},
                           "R02.V3": {"resultado": "cumple"}},
        "incidentes": [{"descripcion": "Cambio sin consentimiento", "evidencias": ["m1"]}, {"descripcion": ""}],
        "falta_evidencia_esencial": True,
        "motivo_provisional": "Sin logs de la gestión",
        "recomendaciones": ["a", "b", "c", "d"],
        "confianza": "media",
    }
    resultado = pautas.validar_evaluacion(data, {"m1"}, pauta)
    assert resultado["criterios"]["R01.V1"] == {"resultado": "cumple", "evidencias": ["m1"], "comentario": "",
                                                "excluida_por_excepcion": False}
    assert resultado["criterios"]["R01.V2"]["resultado"] == "no_aplica"
    assert resultado["criterios"]["R02.V2"]["resultado"] == "no_cumple"
    assert resultado["criterios"]["R03.V1"]["resultado"] == "no_verificable"  # la IA la omitió
    assert [f["codigo"] for f in resultado["fallas_criticas"]] == ["INC1"]
    assert resultado["falta_evidencia_esencial"] is True and len(resultado["recomendaciones"]) == 3

    with pytest.raises(ValueError):
        pautas.validar_evaluacion({"verificaciones": {"R01.V1": "cumple"}, "confianza": "alta"}, set(), pauta)


def test_rubrica_de_version_lee_del_store_y_se_renueva_si_cambia_el_indice():
    store = MemoriaAuditoriaStore()
    store.guardar_manual("v9", _secciones())
    rubrica, todas = pautas.rubrica_de_version(store, "v9")
    assert rubrica["version"] == "v9" and len(todas) == len(_secciones())
    store.manual["v9"] = {}
    store.guardar_manual("v9", [{"codigo": "1.1", "titulo": "Otra", "texto": "x", "orden": 0}])
    assert pautas.rubrica_de_version(store, "v9")[0] is None


def test_csat_decide_con_la_atribucion_del_manual():
    rubrica = _rubrica()
    secciones = pautas.secciones_para_csat(rubrica, _secciones())
    texto = construir_instrucciones(SeccionesManual(secciones, rubrica))
    assert "«No fue culpa del agente» → justificable «SI»" in texto
    assert "«Dudoso» → justificable «TAL VEZ»" in texto
    assert "R02 Gestión (peso 50%)" in texto and "### 9.1" in texto
    assert "Presentación inicial" not in texto  # la rúbrica fija de CSAT ya no se usa
    assert "Datos de cada caso" in texto
    # Culpar al agente exige una falta concreta, relevante y ligada a la molestia del cliente.
    assert "Antes de marcar «NO»" in texto
    assert "la verificación salió bien" in texto and "dejó de responder" in texto
    assert "usa «TAL VEZ», no «NO»" in texto
    # Sin rúbrica en el manual sigue el criterio anterior.
    assert "Presentación inicial" in construir_instrucciones([])


def test_la_evaluacion_pide_un_criterio_estricto():
    pauta = pautas.pauta_desde_rubrica(_rubrica())
    sistema = pautas.construir_mensajes_evaluacion(
        pauta=pauta, transcripcion="m1 hola", agente_nombre="Ana", canal="", clasificacion={}, secciones=[],
        metricas={}, periodo={},
    )[0]["content"]
    assert "CRITERIO DE EXIGENCIA" in sistema
    # Ante la duda, el resultado más bajo; lo que se recomienda corregir no puede quedar como cumple.
    assert "elige el más bajo" in sistema
    assert "no puede quedar como cumple" in sistema
    # Lo estricto no pisa las excepciones del manual ni las reglas ya fijadas.
    assert "excepciones del manual" in sistema
