# SLA de agentes — diseño

**Estado:** aprobado por el usuario el 2026-12-30 (sin aviso en pantalla sobre la atribución).

## Para qué
Ver y descargar el cumplimiento de SLA de cada agente en un período, con los datos de SLA de Chatwoot.

## Qué hace
- Herramienta `/sla-agentes`, grupo Reportes. No guarda nada en base de datos: consulta en vivo.
- Período: hoy, ayer, últimos 6 meses o rango de hasta 185 días (contando ambos extremos), hora de Venezuela. Filtro por turno.
- KPIs: chats con SLA, incumplidos y % de cumplimiento de lo filtrado.
- Tabla ordenable: Agente, Turno, Chats con SLA, Incumplidos, % SLA, 1.ª respuesta, Siguientes respuestas,
  Resolución, Promedio 1.ª respuesta. Los tres tipos pueden sumar más que «Incumplidos».
- Solo cuentan Mañana, Tarde, Noche y Shift Leaders; el resto y los chats sin agente quedan fuera (pedido posterior).
- «Por qué baja la ponderación»: motivos, bandejas y fechas con más incumplidos, en general y por agente, con los
  chats que le faltaron para la nota siguiente y hasta 15 casos con enlace (todos en el Excel).
- Ponderación de 1 a 5 en pasos de 0,5 según el % SLA: 5 desde 97,5 % y medio punto menos cada 2,5 puntos; 1 bajo 80 %.
- Excel: hoja por agente y hoja de chats incumplidos con enlace a Chatwoot, sin datos del cliente.

## Fuera de alcance
Guardar histórico, editar políticas de SLA, gráficos, IA y avisos sobre la atribución.

## Datos (comprobados en vivo, solo lectura)
- `GET /api/v1/accounts/:id/applied_slas/metrics?since&until[&assigned_agent_id]` → `total_applied_slas`,
  `number_of_sla_misses`. Sin `assigned_agent_id` da el total de la cuenta.
- `GET /api/v1/accounts/:id/applied_slas/download?since&until` → CSV con todos los incumplidos: chat, política,
  agente (nombre), equipo, bandeja, etiquetas, enlace y eventos `frt|nrt|rt`. Viene escapado como HTML y sin fecha,
  por eso se pide día por día hasta 31 días y por semanas en períodos más largos (la mitad de tiempo o menos). Si hay menos filas que `number_of_sla_misses`, se muestra un error.
- La lista `applied_slas?page` **no sirve**: Chatwoot no la ordena y repite u omite filas al paginar.
- `GET /api/v2/accounts/:id/summary_reports/agent` → `avg_first_response_time` en segundos o `null`.
- Medido: un día 5–10 s; 1 oct–30 dic (69.141 chats, 4.318 incumplidos) ~30 s por semanas; por días llegó a 65 s. `vercel.json` corta a los 60 s:
  de ahí el máximo de 185 días (`MAX_DIAS`). Seis meses (106.760 chats, 7.089 incumplidos) tardan 35–40 s con 5 consultas
  a la vez y 47 s con 8. Como el margen es justo, los tramos leídos se conservan 10 minutos en memoria del proceso: el
  Excel y los reintentos continúan desde ahí. Si falta algún chat, se olvida todo y se pide volver a consultar.
- Chatwoot registra SLA desde el 10 de agosto de 2026; antes no hay datos.

## Enfoques
1. **Módulo de SLA de Chatwoot (elegido):** cifras idénticas a las de Chatwoot y pocas consultas.
2. Calcular el SLA leyendo los mensajes: atribuye mejor las demoras, pero son miles de consultas.
3. Solo promedios de tiempo: una consulta, pero no dice cuántos chats incumplieron.

## Decisiones propias
- El filtro por turno se aplica en el servidor, para que KPIs, tabla y Excel coincidan siempre.
- Si falla una consulta, se muestra el error; nunca cifras parciales.
- Los agentes sin chats con SLA no se listan.
