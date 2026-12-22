# Análisis de datos con IA: diseño corto

**Intención:** subir uno o varios archivos (CSV, XLSX, DOCX, PDF o TXT) y recibir un análisis completo hecho por IA: de qué tratan, hallazgos con cifras, problemas en los datos, conclusiones y recomendaciones. Es un análisis de una sola vez; no se guarda nada.

## Approaches

1. **Mandar el archivo crudo a la IA.** Es lo más simple, pero las cifras salen inventadas o aproximadas y un CSV grande no entra ni en el prompt ni en los 60 s de Vercel. **Descartado.**
2. **El servidor calcula, la IA interpreta (elegido).** Para cada tabla, pandas calcula un perfil exacto: filas, columnas, tipos, vacíos, duplicados, mín/máx/promedio/mediana, valores más frecuentes y rango de fechas. Con ese perfil y una muestra de filas, la IA redacta el análisis. A los documentos se les extrae el texto. Las cifras son exactas y el prompt queda chico.
3. **Chat con los datos (preguntas de seguimiento).** Necesita guardar estado entre pedidos y gasta más cuota. Queda para más adelante.

## Qué ve el usuario

- **Página nueva:** «Análisis de datos» (`/analisis-datos`), con enlace en el menú del admin y card en Inicio.
- **Formulario:**
  - Varios archivos.
  - Una pregunta o foco, opcional («¿qué agente bajó más?»).
  - Una línea de contexto, opcional («export de chats de noviembre»).
  - Aviso del límite: unos 4 MB en total, por Vercel.
- **Resultado en tarjetas:**
  1. Resumen (de qué tratan los datos).
  2. Respuesta a la pregunta, si se hizo.
  3. Hallazgos clave con cifras.
  4. Calidad de los datos (vacíos, duplicados, valores raros).
  5. Conclusiones.
  6. Recomendaciones.
- **Debajo, el perfil de cada tabla:** una tabla por columna dentro de `table-wrap`, para verificar las cifras que usa la IA.
- **Avisos arriba:** archivo ilegible, `.doc` viejo (pedir que se guarde como `.docx`), PDF escaneado sin texto, texto truncado.
- **Botones:** «Copiar análisis» y «Descargar .md».

## Reglas

- **Lectura de cada formato:**
  - CSV: lector de `utils/archivos.py` (detecta separador y encoding).
  - XLSX: `pandas.read_excel`, cada hoja se trata como una tabla.
  - DOCX: se lee el XML con `zipfile`, sin dependencias nuevas.
  - PDF y TXT: extractor existente del Informe semanal.
- **Lo que recibe la IA:** perfil exacto, hasta 30 filas de muestra por tabla y textos truncados a un tope total, para responder dentro de los 60 s.
- **IA:** la misma conexión que la Auditoría de chats (`AUDITORIA_CHATS_AI_*`, razonamiento `low`, modelo de respaldo), por decisión del usuario el 2026-12-22. Comparte su cupo diario.
- **Formato de la respuesta:** JSON con las seis secciones, parseado de forma tolerante. Si falla el parseo, se muestra el texto tal cual.
- **Sin IA configurada:** se muestra igual el perfil calculado, con un aviso.
- **Datos:** no se guarda nada (ni Supabase ni disco). Las claves quedan solo en el servidor.

## Calls del builder (decididos por Claude)

- **Dependencia nueva `openpyxl`:** pandas la necesita para leer `.xlsx`. Es pura Python y liviana.
- **Cambio en `tools/informe_semanal_cs.py`:** las funciones `generate_weekly_report_{openai,gemini,ollama}` reciben un parámetro opcional `sistema`, con el texto actual por defecto. El Informe semanal no cambia.
- **Dónde va el código:**
  - Lógica pura (lectura, perfil, prompt, parseo) en `utils/analisis_datos.py`.
  - Ruta en `tools/analisis_datos.py`.
  - Template en `templates/analisis_datos.html`.
  - Estilos en `static/styles.css`.
- **Variables de entorno:** ninguna nueva.

## Non-goals

- Gráficos.
- Historial de análisis.
- Imágenes u OCR.
- `.doc` binario.
- Chat de seguimiento.
