# Análisis de datos: informe ejecutivo en PDF (diseño corto)

**Intención:** con el análisis hecho, obtener un informe ejecutivo para mandar a gerencia en PDF.

## Approaches

1. **Sección extra al final de la página.** Es simple, pero no sirve como documento para gerencia: imprimirla arrastra el formulario y el menú. **Descartado.**
2. **Página de informe aparte, con el estilo de los informes de NPS y CSAT (elegido).** Usa `auditoria_informe.css`, el botón «Descargar PDF» (que imprime) y el logo. Como el análisis no se guarda, la página de resultados lleva en un formulario oculto el JSON del análisis y del perfil, y lo envía con POST a `/analisis-datos/informe`, que se abre en una pestaña nueva. Sin almacenamiento y sin una segunda llamada a la IA.
3. **Generar el PDF en el servidor.** Necesita una dependencia pesada (WeasyPrint o similar) y en Vercel es frágil. **Descartado:** los otros informes ya usan la impresión del navegador.

## Qué ve el usuario

- **Botón:** debajo del análisis aparece «Ver informe ejecutivo». No aparece si la IA falló o respondió vacío.
- **Contenido del informe:**
  - Portada:
    - Título (el contexto que escribió o «Análisis de datos»).
    - Fecha y hora.
    - Archivos analizados.
    - Pregunta, si hubo.
  - **Conclusión ejecutiva:** un párrafo de 4 a 6 frases para gerencia.
  - **Indicadores clave:** archivos, tablas, filas, filas duplicadas y % de celdas vacías.
  - **Hallazgos principales**, con cifras.
  - **Riesgos y calidad de los datos.**
  - **Recomendaciones.**
  - **Anexo:** el perfil de cada tabla.
- **PDF:** el botón «Descargar PDF» abre la impresión; ahí se elige «Guardar como PDF».

## Reglas

- **Conclusión ejecutiva:** se agrega a `SECCIONES` como texto (`conclusion_ejecutiva`). La IA la escribe en la misma llamada de hoy. También se ve como tarjeta en la página y en el `.md`. Si la IA no la manda, el informe usa el resumen.
- **Validación en `/analisis-datos/informe`:**
  - Se valida el JSON recibido. El tope es 2 MB, y si es inválido o el análisis viene vacío se muestra un error claro.
  - Las secciones se normalizan con `parsear_analisis`.
  - Todo se escapa con Jinja: nada se guarda ni se ejecuta.
- **Fecha:** se toma en la zona horaria del equipo (`CHATWOOT_TIMEZONE`, por defecto America/Caracas).
- **Recarga de la pestaña:** si se recarga la pestaña del informe (GET), se vuelve a la herramienta.

## Non-goals

- PDF generado en el servidor.
- Guardar informes o tener un historial.
- Editar el informe antes de imprimir.
