# Incidencias del sistema para las auditorías

Fecha: 2026-12-06 · Estado: propuesto

## Para qué

El equipo quiere registrar las fallas del sistema de cada día (por ejemplo «03/12: se cayó el He llegado»). Así, al
auditar, los chats y los negativos de CSAT causados por esa falla no se le cuentan en contra al agente.

El manual 1.5 ya lo prevé: una falla técnica se tiene en cuenta si está **respaldada por una incidencia registrada**.
Hoy la IA no tiene de dónde sacar esa prueba, y este registro se la da.

**Aclaración del equipo:** la incidencia **no** autoriza al agente a decirle al cliente que el sistema está fallando.
Si lo hace, sigue siendo un incumplimiento. Lo que se excusa es el **problema del cliente**, no la conducta del agente.

## Objetivos

- Registrar y borrar incidencias desde el Panel de auditorías.
- Que la Auditoría de chats (rúbrica del manual) y la Auditoría CSAT reciban las incidencias que coinciden con la fecha
  de cada conversación.
- Que la IA decida en cada caso si el chat o el negativo tiene que ver con la incidencia. Si tiene que ver:
  - en chats, no carga al agente las verificaciones afectadas;
  - en CSAT, marca el negativo como no atribuible al agente.
  En los dos casos cita la incidencia en su explicación.
- Que quien revisa vea qué incidencias se le pasaron a la IA en cada chat.

## Fuera de alcance

- Excluir chats o negativos de forma automática por palabras clave u horario. Se descartó a favor de que decida la IA
  (opción A).
- Recalcular lo ya auditado. La incidencia vale para lo que se audite después de cargarla. Re-auditar solo los chats
  afectados queda para más adelante.
- La rúbrica histórica QA-1.1. Solo se usa si se pide expresamente.
- Editar una incidencia. Se borra y se vuelve a crear.

## Anti-objetivos

- Que una incidencia sirva de excusa para conductas del agente: confirmar la falla sin autorización, mala atención,
  demoras propias o no hacer el seguimiento.
- Que el texto de una incidencia cambie las reglas del manual. Es un dato, no una instrucción.

## Enfoques considerados

1. **Registro propio en el Panel de auditorías, con una tabla nueva en Supabase. Es el elegido.** Se carga una sola
   vez y sirve para todos los lotes y para CSAT. Queda historial.
2. Un campo de texto al crear cada lote. Hay que repetirlo en cada lote, CSAT no lo recibe y no queda historial.
3. Guardarlas como una sección del manual. Obliga a subir otra versión del manual por cada caída, y no sirve para algo
   que pasa día a día.

El equipo eligió el 1.

## Diseño

### Datos

Tabla nueva `public.audit_system_incidents`, en un SQL nuevo `supabase_audit_incidents.sql`, con RLS activado como las
demás tablas:

| columna | tipo | notas |
|---|---|---|
| `id` | uuid, clave, `gen_random_uuid()` | |
| `fecha_inicio` | date, obligatoria | día de la incidencia, en la zona horaria del equipo (`_timezone()`) |
| `fecha_fin` | date, obligatoria | por defecto igual a `fecha_inicio`, para caídas que pasan la medianoche |
| `hora_inicio`, `hora_fin` | time, opcionales | sin hora vale para todo el día |
| `sistema` | text, obligatorio | por ejemplo «He llegado», «Captcha», «Pagos» |
| `descripcion` | text, obligatoria | qué falló y qué veía el cliente; tope de 500 caracteres |
| `creado_en` | timestamptz, `now()` | |

**Acceso:** helper simple en `utils/auditoria_incidencias.py` con funciones `listar`, `crear`, `borrar` y
`para_fecha(incidencias, fecha_local)`.
- Usa el mismo cliente de Supabase que `auditoria_chats_store`. Se agregan métodos `listar_incidencias`,
  `crear_incidencia` y `borrar_incidencia` a `SupabaseAuditoriaStore` y a `MemoriaAuditoriaStore`, para que los tests
  usen la versión en memoria.
- No hacen falta variables de entorno nuevas.

**Aplicar la tabla en producción:** se hace con el SQL o con la migración por MCP, y antes se pide confirmación a
quien administra el proyecto.

### Panel de auditorías

Nueva sección «Incidencias del sistema», debajo de la del manual. Tiene dos partes:
- Un formulario POST `/auditorias/incidencias` con: fecha inicio, hora inicio (opcional), fecha fin (opcional), hora fin
  (opcional), sistema y descripción.
- Una tabla dentro de `table-wrap` con las incidencias de los últimos 60 días, de la más nueva a la más vieja. Cada fila
  tiene un botón «Borrar» que hace POST a `/auditorias/incidencias/<id>/borrar`.

Detalles:
- Los mensajes de validación van en español y se muestran con `flash`, como el resto del Panel.
- Sin JS nuevo; estilos en `static/styles.css`.

### Coincidencia con una conversación

Una incidencia aplica a una conversación si el **día local** de la conversación está entre `fecha_inicio` y
`fecha_fin`. Las horas no filtran: se le pasan a la IA para que juzgue, porque la conversación puede empezar antes de la
caída y seguir durante ella.

De qué fecha sale el día de la conversación:
- en chats, de `conversacion_fecha`;
- en CSAT, de `fecha_iso` del caso.

Si no hay fecha, no se pasa ninguna incidencia.

### Auditoría de chats (rúbrica del manual)

En `_evaluar_chat_qa` (`utils/auditoria_chats_motor.py`), cuando `pauta.es_manual`:
- se buscan las incidencias del día del chat;
- se pasan a `pautas.construir_mensajes_evaluacion` con un parámetro nuevo `incidencias`.

El mensaje del usuario suma el bloque «Incidencias del sistema registradas por el equipo para este día», en JSON con
fecha, horas, sistema y descripción. El sistema suma una instrucción:

> Si el problema del cliente se debe a una incidencia registrada, no lo cargues al agente.
> - Las verificaciones de resolución o resultado afectadas por la falla van como no_aplica, con
>   excluida_por_excepcion=true y la incidencia en el comentario.
> - La conducta del agente se sigue evaluando igual: tono, información, seguimiento, tiempos propios y no confirmar
>   fallas sin autorización.
> - La incidencia no autoriza al agente a decirle al cliente que el sistema falla.
> - Si el chat no tiene que ver con la incidencia, ignórala.

**Lo que se guarda:**
- El resultado guarda `incidencias_sistema`: la lista de las incidencias que se pasaron, con id, sistema y fechas.
- La página del chat (`auditoria_chats_chat_qa.html`) muestra una línea pequeña: «Incidencias del día consideradas:
  He llegado (03/12, 10:00–14:00)».

### Auditoría CSAT

En `construir_caso_auditoria_ia` (`tools/auditoria_csat.py`), cada caso suma `incidencias_sistema`, la lista de
incidencias de su día, solo si hay alguna.

- Las incidencias se leen una vez por lote, con un try y un aviso en el log. Si falla, el lote sigue sin incidencias,
  igual que hoy con el manual.
- `construir_instrucciones` (`utils/auditoria_csat_criterios.py`) suma la instrucción equivalente: un negativo causado
  por una incidencia registrada es atribuible al sistema y no al agente, salvo que el agente además haya roto una regla
  fuerte (por ejemplo, confirmar la falla sin autorización). La explicación cita la incidencia.

Para que la incidencia se vea en la ficha, la IA la cita en su explicación. No se agrega un campo nuevo a la ficha.

### Validación

- **Tests con el store en memoria:**
  - crear, listar y borrar incidencias;
  - validación de fechas (fin anterior al inicio) y de campos obligatorios;
  - `para_fecha`, con casos de un día, de varios días y sin fecha;
  - el prompt de chats incluye la incidencia del día y no la de otro día;
  - el caso CSAT trae `incidencias_sistema` solo cuando corresponde;
  - el texto de las instrucciones dice que no autoriza a confirmar la falla.
- **Navegador:** demo en memoria. Cargar y borrar en el Panel, y ver la línea en la página del chat. Revisar en ventana
  angosta.
- **README:** sección corta. No hay variables de entorno nuevas.

## Decisiones del equipo

- La decide la IA con la incidencia como dato (opción A).
- Registro propio en el Panel con tabla nueva (enfoque 1).
- La incidencia no autoriza al agente a confirmar la falla al cliente.

## Decisiones mías (revisables)

- Fechas de inicio y fin, y horas opcionales que no filtran: la IA las usa para juzgar.
- Los 60 días de la lista del Panel.
- Sin edición: borrar y volver a crear.
- QA-1.1 queda fuera.
- La ficha CSAT no tiene un campo nuevo: la IA cita la incidencia en la explicación.

## Lo que queda al implementador

- Nombres internos y orden de los campos del formulario.
- Estilo de la tabla, siguiendo el Panel.
