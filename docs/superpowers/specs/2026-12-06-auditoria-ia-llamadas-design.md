# Auditoría de la IA de llamadas — diseño

## Intención

La IA del Análisis de llamadas de Multiadmin puntúa las llamadas de los agentes con una rúbrica. Queremos
que shift leaders y managers revisen a mano si esa IA puntúa bien. La herramienta saca una muestra
aleatoria de N llamadas dentro de un rango de fechas y crea un Google Sheet listo para auditar, con
una nota humana por cada criterio de la rúbrica.

## Objetivos

- Elegir rango de fechas (desde / hasta) y cantidad de llamadas (ej. 50).
- Sorteo aleatorio simple sobre todas las llamadas del rango; el agente no importa.
- Crear un Google Sheet en Drive con una fila por criterio de cada llamada.
- Asignar el Sheet a un revisor (campo opcional).
- Descarga CSV de respaldo si el webhook falla.

## No objetivos

- La app no guarda resultados ni métricas de la revisión: todo vive en el Sheet.
- No se reparte la muestra por agente ni se filtra por agente.
- No se escribe nada en Multiadmin.
- No se integra con la Auditoría de chats ni con el Panel de auditorías.

## Anti-objetivos

- Que el Sheet exponga el teléfono del cliente, la transcripción o el audio.
- Que la herramienta supere los 60 s de Vercel y falle con muestras normales.
- Que se rompa Usuarios a Sheets o su webhook.

## Restricciones

- Flask server-rendered; patrón de herramienta del AGENTS.md (blueprint en `tools/`, registro en
  `app.py`, template, entrada en `utils/navegacion.py`).
- Sin dependencias nuevas (no hay `openpyxl`; el respaldo es CSV con pandas).
- Vercel `maxDuration: 60`.
- Variables nuevas documentadas en `.env.example` y `README.md`.

## Enfoques considerados

1. **Reutilizar el webhook de Usuarios a Sheets.** Sin configuración nueva, pero su script no está en
   el repo y parece hecho para columnas de usuarios (desplegable de agentes); riesgo de Sheet mal
   formateado.
2. **Apps Script propio, con su código en el repo** — *elegido por el usuario*. Sheet con formato de
   auditoría; requiere publicarlo una vez y configurar una variable de entorno.
3. **Solo descargar archivo.** Lo más simple, pero no crea el Sheet en Drive. Queda como respaldo (CSV).

## Diseño

### Flujo

1. Formulario: desde, hasta (fechas en `CHATWOOT_TIMEZONE`, por defecto America/Caracas), cantidad
   (1–100, por defecto 50), «Asignado a» (texto opcional).
2. Se listan las llamadas del rango con `multiadmin_llamadas.listar_llamadas`, pidiendo día por día
   (como `nombres_en_rango`) para no cargar rangos grandes en una sola petición; los días se piden
   en paralelo y el rango máximo es de 31 días.
3. Se normalizan con `auditoria_llamadas.normalizar_resumen` y se descartan las `sin_conversacion`
   (buzón o < 60 s) y las que no tienen rúbrica/puntaje.
4. `random.sample` de min(N, disponibles). Si hay menos que N, se avisa cuántas salieron.
5. Detalle de cada llamada con `detalle_llamada` en paralelo (ThreadPoolExecutor, ~8 hilos) y
   `cambios_detalle` (ya anonimiza). Las que fallen se omiten y se informa cuántas.
6. Se arman las filas y se envían al webhook propio. Se muestra el enlace al Sheet, el resumen
   (llamadas en el rango, elegibles, muestreadas, fallidas) y un botón para descargar el CSV.

### Columnas del Sheet (una fila por criterio)

Automáticas: `Ticket`, `Agente`, `Fecha`, `Duración (s)`, `Tipo`, `Motivo`, `Puntaje IA general`,
`Criterio`, `Peso %`, `Nota IA %`, `Justificación IA`.
Para el revisor: `Nota humana %`, `¿De acuerdo con la IA?` (desplegable Sí / Parcial / No),
`Comentario`, `Revisor` (prellenado con «Asignado a»).

Una segunda hoja «Coaching IA» con una fila por llamada: Ticket, Agente, aciertos, mejoras y
próximas acciones de la IA, para contexto.

### Apps Script

`apps_script/auditoria_ia_llamadas.gs` en el repo. `doPost` valida el token, crea un spreadsheet
nuevo (en la carpeta configurada en el propio script), escribe encabezados y filas, congela la
fila 1, protege con advertencia las columnas automáticas, pone validación en «¿De acuerdo?» y
«Nota humana %» (0–100), alterna color de fondo por llamada, y devuelve
`{ok, spreadsheet_url, spreadsheet_name}` (mismo contrato que el webhook actual).

Nombre del Sheet: `Auditoría IA llamadas DD/MM–DD/MM · <Asignado a>`.

Variables nuevas: `AUDITORIA_IA_LLAMADAS_WEBHOOK_URL` y `AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN`.
Sin URL configurada, la herramienta sigue funcionando y solo ofrece el CSV.

### Piezas

- `utils/auditoria_ia_llamadas.py`: muestreo, armado de filas y envío al webhook (lógica pura,
  testeable con un cliente Multiadmin falso).
- `tools/auditoria_ia_llamadas.py`: blueprint (GET formulario, POST generar, GET descargar CSV).
- `templates/auditoria_ia_llamadas.html`: formulario + resultado, estilos en `static/styles.css`.
- Entrada en `utils/navegacion.py`, grupo «Calidad», icono «llamada».
- Tests en `tests/test_auditoria_ia_llamadas.py`.

## Decisiones mías (corregibles)

- Tope de 100 llamadas por Sheet, para quedar dentro de los 60 s.
- Se excluyen llamadas sin conversación y sin rúbrica.
- El CSV se arma de nuevo con las mismas filas, guardadas en la sesión temporal (`utils/estado_temporal.py`).
- Hoja extra «Coaching IA» como contexto.

## Para quien construya

Nombres internos, estilos exactos del formulario y manejo fino de errores, siguiendo
`usuarios_a_sheets.enviar_a_apps_script` como modelo de errores del webhook.
