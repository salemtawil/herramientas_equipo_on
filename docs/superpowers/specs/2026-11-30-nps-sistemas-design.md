# NPS por sistema — diseño

## Intención

Cuando un usuario paga en cualquiera de los 8 sistemas puede dejar un puntaje (0–10) y un comentario. El multiadmin muestra eso sistema por sistema, pero el equipo no tiene una vista que compare los sistemas semana a semana ni un registro de a qué detractores ya se les dio seguimiento.

La herramienta nueva sirve para dos cosas:

1. **Ver el NPS de cada sistema por semana** y detectar caídas.
2. **Dar seguimiento a los detractores**: saber quién falta por contactar, quién ya fue contactado y qué se habló con cada uno, sin contactar dos veces a la misma persona.

## Metas, no-metas y anti-metas

- **Metas:** tabla de NPS por sistema y semana, lista de detractores filtrable y estado + nota persistentes en Supabase.
- **No-metas (por ahora):** análisis de temas de los comentarios con IA, alertas automáticas, exportar a Sheets, guardar el histórico completo de respuestas y vista de promotores.
- **Anti-metas:**
  - Escribir algo en el multiadmin, porque es solo lectura.
  - Exponer tokens al navegador.
  - Que un sistema caído rompa toda la página.
  - Que el NPS calculado no coincida con el que muestra el multiadmin para el mismo rango.

## Datos de origen (verificado en el código del multiadmin)

- **Conexión:** la API es `https://admin-api.compi.sh` y usa el mismo token de Cognito y los mismos encabezados que [multiadmin_llamadas.py](../../../utils/multiadmin_llamadas.py).
- **Endpoints:** `GET /projects/<clave>/nps?startDate=<ms>&endDate=<ms>`

| Sistema | Clave |
|---|---|
| Compinche | `compinche` |
| Paripe | `paripe` |
| Ready4Drive | `ready4drive` |
| Complice | `veho` — no acepta fechas: siempre trae todo y se filtra de este lado |
| Camarada | `shipt` |
| Secuaz | `zifty` |
| Chispita | `chispita` |
| OffersFlow | `thunder` |

- **Forma de la respuesta:** una lista, o un objeto con `items`, `Items` o `data`. Cada registro trae `id`/`npsId`, `phoneNumber`, `name`, `score`, `comment` y `createdAt`.
  - `createdAt` puede venir en segundos o en milisegundos: si es menor que 10¹² se multiplica por 1000.
  - `score` puede venir como texto.
- **Id estable de una respuesta:** `id`, o si no `npsId`, o si no `"<teléfono>-<createdAt>"`. Es la misma regla que usa el multiadmin.
- **Escalas (las mismas que el multiadmin):**
  - Promotor 9–10, pasivo 7–8, detractor 0–6.
  - NPS = (promotores − detractores) / respuestas con puntaje × 100.
  - Las respuestas sin puntaje no cuentan para el NPS.

## Enfoques considerados

1. **Leer en vivo y guardar en Supabase solo el seguimiento (elegido).** Cada carga consulta los 8 endpoints en paralelo y calcula al momento. Lo único que no existe en el multiadmin, el estado del seguimiento, se guarda en Supabase. Hay poco que mantener y los datos siempre están al día. El costo es una carga de 1 a 3 segundos y depender de que la API responda.
2. **Sincronizar todas las respuestas en Supabase.** Da cargas rápidas e histórico propio. Se descartó porque obliga a sincronizar a mano (en Vercel no hay tareas programadas fáciles) y duplica datos que ya existen.
3. **Usar el CSV o las vistas del multiadmin.** Se descartó porque no se puede automatizar.

## Diseño

### Piezas (patrón obligatorio de AGENTS.md)

- **`utils/multiadmin_nps.py`:** cliente de solo lectura.
  - `SISTEMAS`: lista con nombre visible y clave de API.
  - `listar_nps(clave, desde_ms, hasta_ms)`: trae y normaliza las respuestas, y en Complice filtra por fechas localmente.
  - `listar_todos(desde_ms, hasta_ms)`: consulta los 8 sistemas con `ThreadPoolExecutor` y devuelve, por cada sistema, sus respuestas o el mensaje de error.
  - Reutiliza `_base_url`, `_headers` y `_token` de `multiadmin_llamadas`, incluido el reintento con token renovado ante 401/403.
- **`utils/nps_calculo.py`:** funciones puras.
  - Clasificar un puntaje.
  - Agrupar por semana (lunes a domingo, zona `America/New_York`).
  - Calcular el NPS y los conteos.
- **`utils/nps_seguimiento_store.py`:** almacén con `SupabaseStore` y `MemoriaStore`, con la misma forma que `incidencias_chats_store.py`.
- **`supabase_nps_followups.sql`:** la tabla.
- **`tools/nps_sistemas.py`:** el blueprint, registrado en `app.py`.
- **`templates/nps_sistemas.html`**
- **Navegación:** entrada en `utils/navegacion.py`, grupo **Datos**, título "NPS por sistema".

### Tabla `nps_followups`

| Columna | Tipo | Nota |
|---|---|---|
| `sistema` | text | clave de API, p. ej. `veho` |
| `respuesta_id` | text | id estable de la respuesta |
| `estado` | text | `pendiente` · `contactado` · `resuelto` |
| `nota` | text | libre |
| `atendido_por` | text | texto libre (la app no tiene login) |
| `nombre`, `telefono`, `puntaje`, `comentario`, `respondido_en` | copia | se guardan la primera vez que se cambia el estado |
| `created_at`, `updated_at` | timestamptz | |

- La clave primaria es (`sistema`, `respuesta_id`) y se escribe con upsert.
- Si un detractor no tiene fila, su estado es "pendiente". No se crean filas por adelantado.

### Pantalla

```
NPS por sistema                         [Últimas 8 semanas ▾] [Actualizar]

┌ NPS por semana ─────────────────────────────────────────────────────┐
│ Sistema      │ 2 nov │ 9 nov │ 16 nov │ 23 nov │ 30 nov │ Rango   │
│ Compinche    │ +72   │ +75   │ +70    │ +74    │ +80    │ +74 (507)│
│              │ (120) │ (131) │ ...                                   │
│ Paripe       │ ...                                                   │
│ Complice     │ ⚠ No se pudo consultar: Multiadmin respondió 500       │
│ Total        │ ...                                                   │
└─────────────────────────────────────────────────────────────────────┘

┌ Detractores (0–6) ── [Sistema ▾] [Semana ▾] [Estado: Pendiente ▾] ──┐
│ Sistema │ Nombre │ Teléfono │ Puntaje │ Comentario │ Fecha │ Estado │
│ Compinche │ Erick A. │ +1317… │ 5/10 │ Sin comentario │ 30 nov │     │
│   [Pendiente ▾] [Nota............] [Atendido por....] [Guardar]       │
└─────────────────────────────────────────────────────────────────────┘
```

- **Cada celda** muestra el NPS y, debajo, el número de respuestas.
- **Celdas con pocas respuestas:** si hay menos de 5, el NPS va en gris para indicar que no es confiable. *(decisión mía)*
- **Fila "Total":** se calcula con todas las respuestas juntas, no como promedio de los NPS de cada sistema. *(decisión mía)*
- **Columna "Rango":** el NPS de todo el periodo seleccionado.
- **Rangos disponibles:** últimas 4, 8 o 12 semanas. El valor por defecto es 8, y la semana en curso sale como parcial. *(decisión mía)*
- **Detractores:** por defecto se ven solo los **pendientes**, con los más recientes primero. Se guarda uno a la vez con un formulario POST por fila, y al guardar se vuelve a la misma vista y filtros (PRG). Las tablas van dentro de `table-wrap` y los comentarios largos hacen wrap.
- **Errores por sistema:** si un sistema falla, aparece un aviso en su fila y el resto se muestra normal.
- **Modo prueba:** un interruptor que guarda el seguimiento en memoria y no en Supabase, como en otras herramientas, porque el `.env` local apunta a producción. La lectura del NPS siempre es real porque es solo lectura.

### Pruebas

- Pruebas unitarias del cálculo:
  - Clasificación de puntajes.
  - NPS con y sin puntaje.
  - Corte de semanas en la zona horaria correcta.
  - Fechas en segundos y en milisegundos.
  - Formas de respuesta: lista, `items`, `Items` y `data`.
- Pruebas del cliente con `requests` simulado:
  - Filtro local de Complice.
  - Error aislado por sistema.
  - Reintento ante 401.
- Prueba del almacén en memoria y de la ruta con el cliente y el almacén falsos.
- Revisión manual en el navegador, en escritorio y en ventana angosta.

## Lo que queda a criterio del constructor

- Nombres internos de las funciones.
- Detalles visuales dentro del estilo actual de `static/styles.css`.
- Cómo mostrar la semana parcial.
- El tiempo máximo de espera por sistema. Se sugieren unos 20 s para no pasar el límite de Vercel.
