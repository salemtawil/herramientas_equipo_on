# NPS por sistema: informe ejecutivo con IA — diseño

## Intención

Dirección necesita ver, en un informe corto, **cómo va el NPS de cada sistema, hacia dónde va y qué riesgos hay**. La herramienta NPS por sistema ya calcula los números. Lo que falta es una lectura ejecutiva de esos números y de los comentarios de los usuarios. Esa lectura debe hacerse con un **criterio que define el equipo** y quedar en un **PDF** que se pueda presentar y volver a consultar tal como se presentó.

## Metas, no-metas y anti-metas

- **Metas:**
  - Un criterio editable y versionado dentro de la herramienta.
  - Generar el informe **semanal o mensual**, según se pida, con comparación contra el periodo anterior y la tendencia.
  - Guardar cada informe con sus números, el texto de la IA y la versión del criterio.
  - Una página imprimible con un botón "Descargar PDF".
- **No-metas:** envío automático por correo, informes programados, análisis por agente y edición manual del texto de la IA. Esto último puede venir después.
- **Anti-metas:**
  - Que la IA calcule o "corrija" números: todos los números los calcula la app.
  - Enviar a la IA nombres o teléfonos.
  - Que un informe ya generado cambie al reabrirlo.
  - Pasar el límite de 60 s de Vercel.

## Enfoques considerados

1. **Generar y guardar en Supabase (elegido).** Se llama una sola vez a la IA. El informe queda fijo y con historial, y abrirlo de nuevo no gasta IA. A cambio hay que crear dos tablas.
2. **Generar al momento sin guardar.** Es más simple, pero no deja historial y el texto cambia cada vez que se abre. Se descartó porque un informe para dirección debe poder consultarse después tal como se presentó.
3. **Que Gemini calcule el NPS a partir de las respuestas.** Se descartó porque los números podrían no coincidir con los de la herramienta.

## Diseño

### IA

- Se usa **la misma conexión de IA que las auditorías** (`utils/ia_chat.py`, variables `AUDITORIA_CHATS_AI_*`; en producción apunta a Gemini). *(Cambio del 2026-11-30: al principio se usaba `GEMINI_API_KEY` del Informe Semanal CS, que no estaba configurada.)*
- Solo se comparte la conexión. Las instrucciones son únicamente el criterio de NPS y el prompt del informe; nunca el manual ni los criterios de la auditoría de chats.
- Una sola llamada por informe, con respuesta JSON y timeout de 40 s. Si el modelo principal da límite de uso y queda tiempo, se prueba una vez con `AUDITORIA_CHATS_AI_MODEL_RESPALDO`.
- **Errores:** si falta la clave o la IA falla, no se guarda nada y se muestra un mensaje claro.

### Qué se envía a la IA

- **El criterio activo**, como instrucciones.
- **Los números calculados por la app, por sistema:**
  - NPS del periodo y del periodo anterior, y la variación entre ambos.
  - Respuestas, promotores, pasivos y detractores.
  - La serie de tendencia: las 8 semanas previas en un informe semanal, o los 6 meses previos en uno mensual.
- **Los comentarios del periodo**, sin nombre ni teléfono:
  - Se pasan por `anonimizar()` de `utils/auditoria_chats_transcripcion.py` (oculta correos, teléfonos y números largos).
  - Cada comentario se recorta a 300 caracteres.
  - Se envían como máximo 400. Primero van todos los de detractores, luego los de pasivos y, si queda cupo, los de promotores. *(decisión mía)*
- **Avisos de datos:** a la IA se le indica que un sistema con menos de 5 respuestas es poco confiable y que no debe sacar conclusiones fuertes de él.

### Qué devuelve la IA (JSON)

```json
{
  "resumen_ejecutivo": ["3–5 frases para dirección"],
  "sistemas": [{"clave": "paripe", "estado": "estable|atencion|riesgo", "lectura": "...", "temas": ["..."]}],
  "riesgos": [{"sistema": "paripe", "nivel": "alto|medio|bajo", "descripcion": "...", "evidencia": "...", "recomendacion": "..."}],
  "temas_detractores": [{"tema": "...", "menciones": 12, "sistemas": ["paripe"], "ejemplo": "cita anonimizada"}],
  "recomendaciones": ["..."]
}
```

- La app valida esta estructura. Ignora los sistemas desconocidos y si faltan campos los muestra vacíos, sin romper la página.

### Periodos

- **Informe semanal:** se puede elegir cualquiera de las últimas 12 semanas completas. Por defecto, la última completa. Se compara con la semana anterior y la tendencia es de 8 semanas.
- **Informe mensual:** se puede elegir cualquiera de los últimos 6 meses completos. Por defecto, el último completo. Se compara con el mes anterior y la tendencia es de 6 meses.
- En ambos casos se usa la hora de Nueva York y los periodos van de lunes a domingo o del día 1 al último del mes.
- La app trae del multiadmin solo el rango necesario y reutiliza `multiadmin_nps.listar_todos` y `nps_calculo`.

### Criterio

- Hay una página aparte: `/nps-sistemas/criterio`.
  - Muestra el criterio activo en un cuadro de texto, con el botón "Guardar como nueva versión", que la deja activa.
  - Muestra el historial de versiones, con fecha, quién la creó y la opción de activar una anterior.
- Si no hay ninguna versión guardada, se usa un **criterio base** que viene en el código. *(lo redacto yo; el equipo lo ajusta)* Cubre:
  - Qué cuenta como riesgo: una caída de 10 o más puntos frente al periodo anterior, NPS negativo, detractores en aumento dos periodos seguidos o una queja repetida en varios comentarios.
  - El tono ejecutivo.
  - No inventar causas sin evidencia.
  - Señalar cuando hay pocas respuestas.

### Tablas en Supabase (`supabase_nps_ai.sql`)

- **`nps_ai_criteria`:**
  - `version` (int, clave primaria), `texto`, `activo` (bool; solo uno activo), `creado_por` y `created_at`.
- **`nps_ai_reports`:**
  - `id` (uuid), `tipo` (`semanal|mensual`), `periodo_inicio` y `periodo_fin` (date), `etiqueta`.
  - `criterio_version`, `modelo`.
  - `datos` (jsonb con los números y la tendencia que se mostraron) y `analisis` (jsonb con la respuesta de la IA).
  - `creado_por` y `created_at`.
- Ambas tienen RLS activado sin políticas, como el resto de las tablas.

### Pantallas

- **Nueva sección "Informe ejecutivo con IA"** en `/nps-sistemas/`, debajo de los detractores:
  - Selector Semanal/Mensual y el periodo.
  - Campo "Generado por", recordado con cookie como "Atendido por".
  - Botón **Generar informe** y un enlace a "Editar criterio".
  - Lista de los últimos 20 informes, con tipo, periodo, versión del criterio, fecha y un enlace para abrirlo.
- **Página imprimible `/nps-sistemas/informes/<id>`**, con el estilo de los informes de auditoría (reutiliza `auditoria_informe.css`):
  1. Portada: título, tipo y periodo, fecha de generación, versión del criterio y modelo.
  2. Resumen ejecutivo.
  3. Tabla por sistema: NPS del periodo, NPS anterior, variación con flecha, respuestas, detractores y el estado que asignó la IA.
  4. Tendencia: un gráfico de líneas del NPS por sistema, que reutiliza `grafico_lineas` de `utils/panel_auditorias_graficos.py` si encaja, con la tabla de datos como respaldo.
  5. Riesgos, ordenados por nivel.
  6. Temas de los detractores, con su cita anonimizada.
  7. Recomendaciones.
  8. Pie: "Números calculados por la app; análisis redactado por IA con el criterio vN".
- **Modo prueba:** genera el informe con Gemini real, pero lo guarda en memoria y no en Supabase. Lo mismo pasa con las versiones del criterio.

### Pruebas

- Pruebas unitarias:
  - Armar los periodos semanal y mensual, y su periodo anterior.
  - Seleccionar y recortar los comentarios, con el tope de 400 y la prioridad por categoría.
  - Anonimizar.
  - Validar el JSON de la IA, incluidos campos faltantes y sistemas desconocidos.
- Almacenes en memoria de criterios e informes.
- Prueba de ruta con Gemini simulado: genera y guarda, y luego la página imprimible muestra los números y el texto.
- Prueba de errores: sin clave, respuesta 429 o JSON inválido; en ningún caso se guarda nada.
- Verificación manual de la página imprimible y de la vista previa de impresión.

## Lo que queda a criterio del constructor

- La redacción exacta del criterio base y del prompt.
- Los nombres internos.
- Los detalles visuales dentro del estilo de `auditoria_informe.css`.
