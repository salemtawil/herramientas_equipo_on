# herramientas_equipo_on-revision

App Flask con utilidades internas para procesar CSVs, consultar usuarios activos, auditar reportes y administrar breaks reservables.

## Decisión de arquitectura: aplicación pública

La aplicación es pública por decisión definitiva (2026-09-26): cualquier persona que conozca o descubra la URL puede acceder y usar todas sus herramientas, incluidas las que modifican datos, crean Google Sheets o consumen APIs de pago.

- No hay autenticación, login, roles ni permisos, y no se usa Vercel Authentication. Es una decisión aceptada, no un pendiente.
- No hay protección CSRF basada en sesiones.
- La URL no es privada ni está protegida. `noindex`, `robots.txt`, comprobar la cabecera `Origin` o usar una URL difícil de adivinar pueden reducir tráfico accidental, pero **no son control de acceso**.
- Por eso las medidas de protección se centran en limitar el abuso y el coste (tamaños, tiempos, cuotas, confirmaciones, registros sin secretos y alertas de consumo), no en impedir el acceso.

## Identidad de marca

Logo, isotipo, favicon y paleta de Compinche en `static/brand/` (guía de uso en `static/brand/README.md`).

## Correr localmente

1. Crea y activa un entorno virtual.
2. Instala dependencias:

```bash
pip install -r requirements.txt
```

3. Define variables de entorno según las herramientas que vayas a usar.
   En local puedes crear un archivo `.env`; la app lo carga automáticamente al iniciar.
4. Ejecuta la app:

```bash
python app.py
```

La app levanta en modo local con la `FLASK_SECRET_KEY` por defecto de desarrollo si no defines una propia.

## Pruebas

El único comando oficial es pytest:

```bash
pip install pytest
python -m pytest
```

Funciona desde la raíz o desde cualquier otro directorio (`python -m pytest ruta/al/repo/tests`).

- `tests/conftest.py` aísla la suite: no carga el `.env` real, elimina las variables de integraciones y todas las variables `*_PROXY`, usa un store de turnos temporal (nunca `data/turnos_trabajo.json`) y bloquea toda conexión de red que no sea `localhost`. Un test que intente salir a la red falla indicando su nombre.
- **No uses `python -m unittest` directamente**: omite `conftest.py`, así que no hay aislamiento y puede leer el `.env` local, contactar servicios reales y escribir en `data/turnos_trabajo.json`.
- Las pruebas de navegador (`test_usuarios_activos_navegador.py`, `test_navegacion_responsive.py`) usan Playwright, que es opcional y no está en `requirements.txt`. Si no está instalado se omiten. Para activarlas: `pip install playwright` y `python -m playwright install chromium`.
- Para no generar `__pycache__`, se puede ejecutar con `PYTHONDONTWRITEBYTECODE=1`.

## Variables de entorno importantes

Obligatoria en producción:

- `FLASK_SECRET_KEY`

Opcionales según funcionalidad:

- `APPS_SCRIPT_WEBHOOK_URL`
- `APPS_SCRIPT_WEBHOOK_TOKEN`
- `COMPINCHE_ID_TOKEN`
- `COMPINCHE_REFRESH_TOKEN`
- `COMPINCHE_CLIENT_ID`
- `COMPINCHE_CLIENT_SECRET`
- `COMPINCHE_USERNAME`
- `COMPINCHE_PASSWORD`
- `COMPINCHE_USER_POOL_ID`
- `MULTIADMIN_API_BASE_URL`
- `MULTIADMIN_ID_TOKEN`
- `MULTIADMIN_REFRESH_TOKEN`
- `MULTIADMIN_PROVISIONED_TOKEN`
- `MULTIADMIN_CLIENT_ID`
- `MULTIADMIN_CLIENT_SECRET`
- `MULTIADMIN_USERNAME`
- `MULTIADMIN_PASSWORD`
- `MULTIADMIN_USER_POOL_ID`
- `MULTIADMIN_USERS_SINCE_EXPIRATION`
- `AWS_ACCESS_KEY_ID`
- `AWS_SECRET_ACCESS_KEY`
- `AWS_DEFAULT_REGION`
- `LOG_LEVEL`
- `MAX_CONTENT_LENGTH` (bytes; por defecto `52428800` = 50 MB)
- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`
- `OPENAI_API_KEY`
- `OPENAI_WEEKLY_REPORT_MODEL`
- `GEMINI_API_KEY`
- `GEMINI_WEEKLY_REPORT_MODEL`
- `WEEKLY_REPORT_AI_PROVIDER`
- `OLLAMA_BASE_URL`
- `OLLAMA_WEEKLY_REPORT_MODEL`
- `AUDITORIA_CHATS_AI_BASE_URL` (por defecto `https://api.groq.com/openai/v1`)
- `AUDITORIA_CHATS_AI_MODEL` (por defecto `openai/gpt-oss-120b`)
- `AUDITORIA_CHATS_AI_API_KEY` (sin clave, la auditoría con IA queda desactivada)
- `AUDITORIA_CHATS_AI_MODEL_RESPALDO` (opcional: modelo que se usa si el principal está saturado, tarda demasiado o agotó su cupo diario)
- `INCIDENCIAS_CHATS_AI_CUPO_DIARIO` (opcional, Incidencias de chats: máximo de chats confirmados con IA por día; 10 por defecto)
- `AUDITORIA_CHATS_AI_RAZONAMIENTO` (opcional: `low`, `medium`, `high`; menos razonamiento = respuestas más rápidas y menos tokens. Vacía = la auditoría de chats pide `low` y, si el modelo no lo acepta, reintenta sin razonamiento; las demás herramientas no lo envían. `auto` = no se envía y decide el proveedor)
- `AUDITORIA_CHATS_AI_CUPO_DIARIO` (peticiones diarias que permite el plan de la IA; solo sirve para avisar en el selector; cada chat usa ~1,1; por defecto `20`, `0` lo oculta)
- `AUDITORIA_CHATS_COLA_TOKEN` (opcional): activa la cola de ejecución. Es el token que pg_cron envía a `POST /auditoria-chats/cola/procesar`; sin él la ruta responde 404 y los lotes se procesan a mano.
- `AUDITORIA_CHATS_MANUAL_VERSION` (respaldo: versión del manual que se usa solo si no hay ninguna activada en el Panel de auditorías; por defecto `3.0`)
- `CSAT_AI_MAX_CASES` (negativos que la Auditoría CSAT revisa con IA en cada paso; el botón repite pasos hasta revisar todos los pendientes; por defecto `1`, igual que la Auditoría de chats, para que el modelo responda a tiempo y el respaldo alcance a intentarse. La Auditoría CSAT usa la misma IA que la Auditoría de chats: `AUDITORIA_CHATS_AI_*`)
- `CHATWOOT_BASE_URL`
- `CHATWOOT_ACCOUNT_ID`
- `CHATWOOT_API_ACCESS_TOKEN`
- `CHATWOOT_TIMEZONE`
- `AUDITORIA_IA_LLAMADAS_WEBHOOK_URL` y `AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN` (opcionales, Auditoría IA de llamadas: webhook del Apps Script que crea el Google Sheet; sin URL la herramienta solo ofrece el CSV)

## Deploy en Vercel

Configuración actual:

- entrypoint: `app.py`
- runtime: `@vercel/python`
- rutas: todo entra por `app.py`

Antes de desplegar:

1. Configura `FLASK_SECRET_KEY` en Vercel.
2. Si usarás `usuarios_a_sheets`, configura `APPS_SCRIPT_WEBHOOK_URL` y, si aplica, `APPS_SCRIPT_WEBHOOK_TOKEN`. El webhook es `apps_script/usuarios_a_sheets.gs` (propiedad del script `WEBHOOK_TOKEN` con el mismo valor y, opcional, `CARPETA_ID`); ubica las columnas por nombre, así acepta las extra como la de comentarios de NPS. Al cambiarlo, publícalo como «Nueva versión» de la misma implementación para que la URL `/exec` no cambie.
3. Si usarás el diagnóstico de promo de Compinche dentro de `usuarios_activos`, configura los tokens de Compinche.
4. Si usarás el módulo `break_admin`, configura:
   - `SUPABASE_URL`
   - `SUPABASE_SERVICE_ROLE_KEY`
5. Para que `turnos_trabajo` guarde cambios compartidos entre admins, ejecuta en Supabase el SQL de `supabase_work_shift_state.sql`.
   Usa las mismas variables:
   - `SUPABASE_URL`
   - `SUPABASE_SERVICE_ROLE_KEY`
6. Si esperas refresco automático del token de Compinche vía Cognito, configura también:
   - `AWS_ACCESS_KEY_ID`
   - `AWS_SECRET_ACCESS_KEY`
   - `AWS_DEFAULT_REGION=us-east-1`
   - `COMPINCHE_USERNAME`
   - `COMPINCHE_PASSWORD`
   - `COMPINCHE_USER_POOL_ID=us-east-1_KRph7TcMm` si el login necesita `ADMIN_USER_PASSWORD_AUTH`.
   - `COMPINCHE_CLIENT_SECRET` solo si el App Client de Cognito usa client secret.
7. Si usaras `usuarios_activos` con datos completos del Multiadmin nuevo, configura al menos una forma de autenticacion:
   - `MULTIADMIN_PROVISIONED_TOKEN`, o
   - `MULTIADMIN_ID_TOKEN` junto con `MULTIADMIN_REFRESH_TOKEN`, o
   - `MULTIADMIN_USERNAME` y `MULTIADMIN_PASSWORD`.
   Si no configuras estas variables, la app usa el endpoint Lambda legado, que solo trae agregados basicos.
8. Si usaras `reporte_agentes` con Chatwoot, configura:
   - `CHATWOOT_BASE_URL` (para Chatpatch: `https://chat.mybrandpatch.com`)
   - `CHATWOOT_ACCOUNT_ID`
   - `CHATWOOT_API_ACCESS_TOKEN`
   - `CHATWOOT_TIMEZONE` (por defecto `America/Caracas`)

## Renovar tokens de Multiadmin

Cuando Usuarios activos avisa que el refresh token de Multiadmin expiró:

1. Doble clic en `tools/renovar_tokens_multiadmin.bat`.
2. Primero intenta renovar con el refresh token guardado, sin pedir nada. Si ya venció, pide el teléfono/usuario y la contraseña de Multiadmin una sola vez y ofrece guardarlos en `.env.multiadmin.local` (solo en tu equipo; Git lo ignora). Si Multiadmin envía un código por SMS, también lo pide.
3. Actualiza `.env` y `.env.vercel.multiadmin.tokens` y copia al portapapeles `MULTIADMIN_ID_TOKEN` y `MULTIADMIN_REFRESH_TOKEN`.
4. Pégalas en Vercel (Settings > Environment Variables, Production) y haz Redeploy.

Solo usa la biblioteca estándar de Python (no necesita boto3 ni credenciales de AWS). Opciones: `--cambiar-credenciales`, `--iniciar-sesion` (no usar el refresh token) y `--sin-validar`.

## Persistencia en Vercel

En Vercel el sistema de archivos solo es escribible en `/tmp`, que es propio de cada instancia y se pierde al reciclarla.

- `turnos_trabajo` usa Supabase si `TURNOS_TRABAJO_STORAGE=supabase`, o si esa variable no existe y están `SUPABASE_URL` y `SUPABASE_SERVICE_ROLE_KEY`. Con `TURNOS_TRABAJO_STORAGE=local`, o sin esas dos variables, guarda en `/tmp/turnos_trabajo.json`: fuera de Vercel la pantalla muestra «Local»; en Vercel muestra «Almacenamiento temporal» y un aviso. Si Supabase está configurado pero falla, guarda en `/tmp`, muestra «Almacenamiento temporal» y un aviso de que Supabase no respondió.
- `break_admin` exige `SUPABASE_URL` y `SUPABASE_SERVICE_ROLE_KEY`; sin ellas muestra un error de configuración y no guarda nada.
- El snapshot de `usuarios_activos` y los análisis temporales de `auditoria_csat`, `auditoria_salientes` y `usuarios_a_sheets` viven en el directorio temporal del runtime. En una instancia nueva, `usuarios_activos` muestra el estado inicial hasta que alguien pulse «Actualizar datos».

## Endurecimiento de la app pública (lote 5a)

Estas medidas reducen riesgos accidentales y de navegador. **No son control de acceso**: la app sigue siendo pública.

- Cabeceras en todas las respuestas: `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: SAMEORIGIN` y un `Permissions-Policy` que desactiva cámara, micrófono, geolocalización, pagos, USB y similares (la app no usa ninguno).
- `X-Robots-Tag: noindex, nofollow, noarchive` en HTML, JSON y descargas, `<meta name="robots">` en las plantillas y `/robots.txt` con `Disallow: /`. Solo piden a los buscadores que no indexen; cualquiera con la URL puede entrar igual.
- `Content-Security-Policy-Report-Only`: solo observa, no bloquea nada y no envía reportes a ningún servidor. Hoy registraría los `<script>` en línea de las plantillas, los `onclick`/`onload` de Usuarios activos y los `style=""` que dibujan barras en Reporte de agentes y Auditoría CSAT. Hay que moverlos a `static/` antes de pasar a una CSP que bloquee.
- No se envía HSTS: antes hay que confirmar que el dominio definitivo y todos sus subdominios sirven solo HTTPS.
- Caché: HTML, JSON y descargas llevan `Cache-Control: no-store`. `styles.css` y `app.js` pedidos con su versión actual (`?v=`, ver `ASSET_VERSIONS` en `app.py`) llevan `public, max-age=31536000, immutable` y `Vercel-CDN-Cache-Control: public, max-age=86400`; cualquier otra versión, o un archivo estático sin versión, lleva `no-cache`. En Vercel `/static/` lo sirve la misma función de Flask (por `vercel.json`), así que estas cabeceras son las que aplican. **Al cambiar `styles.css` o `app.js`, sube su número en `ASSET_VERSIONS`.**
- Confirmación explícita (diálogo accesible; sin JavaScript el formulario se envía como antes) para eliminar una reserva, desactivar turnos y horarios de breaks, limpiar asignaciones de turnos, confirmar la migración de turnos a Chatwoot y crear un Google Sheet. Limpiar sigue exigiendo escribir `SI`.
- Los formularios `POST` bloquean el doble envío mientras la petición está en curso; conservan el nombre y valor del botón pulsado y, en las descargas, se liberan a los pocos segundos.
- `/usuarios-activos/compinche/promo-diagnostico` solo acepta `POST` (un `GET` devuelve `405` sin llamar a servicios externos). La respuesta JSON no cambió.
- Almacenamiento de turnos: al arrancar se registra el modo (`local`, `temporal`, `supabase` o `fallback`) sin URL, claves ni texto de excepciones. En Panel principal, Turnos de trabajo y Reporte de agentes aparece un aviso si en Vercel se guarda en `/tmp` porque Supabase no está configurado, o si Supabase falló y se usó `/tmp`.

### Límites: situación actual y propuesta (pendiente de aprobación)

No se cambió ningún límite. En Vercel el cuerpo de cada petición está limitado a 4,5 MB (respuesta `413 FUNCTION_PAYLOAD_TOO_LARGE` de la plataforma, antes de llegar a Flask).

| Límite | Máximo actual | Uso esperado | Propuesta | Impacto | Variable | Respuesta HTTP |
| --- | --- | --- | --- | --- | --- | --- |
| Cuerpo total de la petición | 50 MB en Flask; 4,5 MB efectivos en Vercel | CSV de pocos MB | 5 MB | Local se comporta igual que Vercel | `MAX_CONTENT_LENGTH` | 413 (HTML o JSON) |
| Campos de formulario sin archivo | 8 MB | Textos del informe y estados firmados | Sin cambio | — | `MAX_FORM_MEMORY_SIZE` | 413 |
| CSV descomprimido | 25 MB | < 5 MB | Sin cambio | — | (constante en `utils/archivos.py`) | Error en pantalla |
| Archivos de Informe Semanal CS | 40 MB por archivo, sin límite de cantidad | 1–3 archivos | 4 MB en total y 5 archivos | Menos coste de IA por envío | nueva, a definir | 413 / error en pantalla |
| Casos de CSAT auditados con IA | Todos los pendientes, de a 1 por paso | 5–10 | Sin cambio; considerar tope diario | Cupo de la IA de Auditoría de chats | `CSAT_AI_MAX_CASES` | Mensaje en pantalla |
| Rango de fechas de Chatwoot | Sin máximo | 1–7 días | 31 días | Evita consultas largas | nueva, a definir | Error en pantalla |
| Duración de la función | 300 s (Hobby y Pro por defecto) | < 60 s | Sin cambio | — | `vercel.json` | 504 de Vercel |

## Conectar IA para Informe Semanal CS

Opción recomendada para Vercel: Gemini API.

```env
GEMINI_API_KEY=tu_api_key
WEEKLY_REPORT_AI_PROVIDER=gemini
GEMINI_WEEKLY_REPORT_MODEL=gemini-2.5-flash
```

En Vercel, configura esas mismas variables como Environment Variables.

Para usar OpenAI en local, crea `.env` en la raíz del proyecto:

```env
OPENAI_API_KEY=tu_api_key
WEEKLY_REPORT_AI_PROVIDER=openai
OPENAI_WEEKLY_REPORT_MODEL=gpt-4.1-mini
```

Luego reinicia Flask.

También puedes usar Ollama local:

```env
WEEKLY_REPORT_AI_PROVIDER=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_WEEKLY_REPORT_MODEL=qwen2.5:7b
```

## Auditoría de chats

`/auditoria-chats/` toma chats al azar de Chatwoot por agente y rango de fechas, los audita con IA según una pauta fija de 7 criterios (saludo, comprensión, exactitud, resolución, tono, tiempos y cierre) y deja la revisión final a una persona. Los resultados se guardan en Supabase para ver el historial semanal por agente.

Puesta en marcha:

1. Ejecuta `supabase_chat_audits.sql` en el editor SQL de Supabase (crea `chat_audit_batches` y `chat_audits`).
2. Crea una API key en [console.groq.com](https://console.groq.com) y, en *Data Controls*, activa **Zero Data Retention** para que Groq no conserve el texto de los chats.
3. Configura en `.env` y en Vercel:

```env
AUDITORIA_CHATS_AI_API_KEY=tu_api_key_de_groq
# Opcionales (estos son los valores por defecto):
AUDITORIA_CHATS_AI_BASE_URL=https://api.groq.com/openai/v1
AUDITORIA_CHATS_AI_MODEL=openai/gpt-oss-120b
```

El conector usa la API compatible con OpenAI, así que puedes cambiar de proveedor solo con estas variables: OpenRouter (`https://openrouter.ai/api/v1`), Ollama local (`http://127.0.0.1:11434/v1`), Gemini (`https://generativelanguage.googleapis.com/v1beta/openai`) u OpenAI (`https://api.openai.com/v1`).

Cómo funciona:

- Si la IA responde 503 (saturada) o tarda más de 60 s, el chat no se marca como error: se prueba el modelo de respaldo (si está configurado) o se espera 30 s y se reintenta. Cada modelo de Gemini tiene su propio cupo diario, así que un respaldo también suma capacidad. En el diagnóstico JSON de cada lote figura qué modelo auditó cada chat.
- Cada lote se procesa **un paso por petición** (elegir los chats de un agente, leer un chat o auditar un chat), para no superar el tiempo máximo de Vercel. El botón «Procesar lote» repite los pasos; sin JavaScript, «Procesar siguiente» avanza uno por clic. Se puede pausar y retomar.
- Antes de enviar un chat a la IA se ocultan correos, teléfonos y números largos. La transcripción solo se guarda mientras se procesa y se borra al terminar; para revisar se vuelve a leer en vivo desde Chatwoot.
- Se marcan para revisión humana los chats con nota ≤ 3, cliente insatisfecho, confianza baja o error de IA, y además un 10 % al azar del resto como control.
- Los planes gratuitos tienen un cupo diario (por ejemplo, Gemini 2.5/3 Flash gratis: 20 peticiones al día; Groq: unos 60 chats). El selector de agentes avisa cuando el lote supera `AUDITORIA_CHATS_AI_CUPO_DIARIO`. Si se agota el cupo, el lote queda en «Límite diario de la IA alcanzado; retoma mañana». Conviene crear lotes por turno o por grupos de agentes.
- **Crear un lote:** se elige el período y a quién auditar (un botón por turno o agentes sueltos). La cantidad de chats, las llamadas, las bandejas y los enlaces con Análisis de llamadas vienen con valores por defecto dentro de «Opciones». La barra inferior resume el lote y avisa antes de crearlo si se pasa del límite de agentes. «Tus lotes» muestra el avance de cada lote (Supabase devuelve solo los totales, sin bajar los chats).
- **Cola de ejecución:** todo lote nuevo entra en la cola de ejecución (en el lote se puede «Quitar de la cola» o volver a «Poner en cola»). Los lotes en cola se procesan solos, de uno en uno y en orden de creación, sin dejar ninguna página abierta. Si se agota el cupo diario, la cola espera al reinicio de Gemini (medianoche del Pacífico + 5 min; 4:05 a. m. de Caracas en invierno de EE. UU., 3:05 a. m. en verano) sin gastar llamadas. El disparador es un job de pg_cron en Supabase que cada minuto llama a `POST /auditoria-chats/cola/procesar` con `Authorization: Bearer <AUDITORIA_CHATS_COLA_TOKEN>`; ver el final de `supabase_chat_audits.sql`. Cada llamada trabaja unos 35 s de su minuto (varios chats seguidos) y termina antes de los 60 s de Vercel: la IA recibe solo el tiempo que queda; si responde saturada (503), se espera 8 s y se reintenta hasta 2 veces.
- Un chat ya auditado no vuelve a elegirse. Borrar un lote libera sus chats.
- El filtro usa el agente asignado al final de la conversación: un chat transferido cuenta para quien lo tiene al cierre.

### Pauta QA-1.1 y manual de procedimientos

QA-1.1 es la rúbrica histórica de Compinche (17 criterios ponderados, puntaje QA de 0 a 100, fallas críticas CR01–CR10) con las secciones aplicables del Manual de Procedimientos. Los lotes nuevos ya no la usan (se auditan con la rúbrica del manual activo, ver más abajo); se conserva tal cual para los lotes creados con ella. Los lotes más antiguos siguen mostrándose con la pauta de 7 criterios.

- Cada chat usa **~1,1 llamadas a la IA**: el motivo y los procedimientos (P01–P14) se identifican de a tandas de hasta 8 chats leídos en una sola llamada (con un solo chat se usa el mensaje de siempre; si la tanda no sale bien, esos chats se clasifican de a uno); después una llamada por chat evalúa con la rúbrica y solo las secciones del manual que aplican (más las generales: 1.1.1, 1.1.3, 1.1.8 y 1.2.5). El selector muestra el cupo en chats por día (`AUDITORIA_CHATS_AI_CUPO_DIARIO` / 1,125).
- La evaluación pide un **criterio estricto**: «cumple» solo con evidencia clara de que se cumplió por completo; ante la duda, el resultado más bajo; lo que se recomienda corregir en el chat no puede quedar como «cumple»; un 100 es excepcional. Las excepciones del manual se mantienen.
- Al terminar los chats, **una llamada más por agente** resume con IA sus puntos fuertes, áreas de mejora y recomendaciones (se guarda en `alcance_detalle.resumen_chats`). Se ve en «Feedback por agente» y en el informe PDF; «Regenerar resumen con IA» lo vuelve a pedir (por ejemplo, tras revisar chats). «PDF del agente» abre el informe solo con ese agente (`/informe?agente=<id>`).
- **Consumo de IA:** cada lote muestra los tokens gastados (total, promedio por chat y por llamada, cuántos fueron de razonamiento y cuántos salieron de la caché del proveedor); el diagnóstico JSON los trae por chat. Sirve para decidir dónde recortar.
- **Muestra recomendada (por defecto):** al crear el lote no hay que contar antes. La cola lista los chats sin auditar del período de cada agente, calcula cuántos hacen falta para que la nota media quede a unos ±10 puntos de la que darían todos (95 % de confianza; 446 chats → 80, máximo 96) y los elige al azar. Los que no son auditables se descartan al leerlos, sin gastar IA, y la cantidad se recalcula con la proporción de auditables que va apareciendo (321 chats con ~59 auditables → 37). El lote muestra por agente cuántos encontró, descartó, estimó auditables y eligió. También se puede pedir una cantidad fija o todos. «Contar los chats auditables antes de crear el lote» es opcional: da el número exacto y ofrece por agente «Muestra de N» o «Auditar estos N».
- El QA y el estado los calcula la app: cumple 100 %, parcial 50 %, no cumple 0 %; «no aplica» y «no verificable» no cuentan. ≥ 85 APROBADO, 70–84 NECESITA MEJORAR, < 70 NO APROBADO. Las fallas críticas que detecta la IA quedan como sospechosas (PENDIENTE DE REVISIÓN) hasta que una persona las confirma (NO APROBADO) o las descarta. El «% verificable» se muestra como indicador de confiabilidad.
- Los tiempos (primera respuesta, esperas de más de 3 min, seguimiento y cierre) los calcula la app con los segundos de Chatwoot, separando lo atribuible al agente evaluado cuando hubo traspasos.
- El manual es de uso interno: se guarda en la tabla `chat_audit_manual` de Supabase (sin acceso desde el navegador) y no está en el repositorio. Se gestiona desde el **Panel de auditorías** (`/auditorias/`): se sube el manual (TXT o Markdown recomendado; también PDF) con un número de versión, queda como borrador (el panel avisa si faltan secciones que usan las auditorías), se activa y desde ahí lo usan los lotes nuevos de chats y la Auditoría CSAT. Las versiones que no están activas se pueden borrar, salvo que un lote de chats en curso o con errores por reintentar las use. Los lotes ya creados siguen con su versión.
- En TXT o Markdown cada sección empieza en su propia línea con su número y título (`1.1.1 Atención por chat` o `### 1.1.1 Atención por chat`); se conservan tablas, listas y saltos de línea, y si el archivo trae un ÍNDICE al principio se salta. Los números deben ir en orden. En PDF el corte usa el ÍNDICE y el texto pierde tablas y saltos de línea.
- Archivos de más de 4 MB (límite de Vercel) se cargan con el script; quedan como borrador y se activan en el panel:

```bash
pip install -r requirements-dev.txt
python scripts/cargar_manual_auditoria.py "Manual de Procedimientos.md" --version 3.1 --dry-run   # revisa el corte
python scripts/cargar_manual_auditoria.py "Manual de Procedimientos.md" --version 3.1
```

- Sin manual activo (o el de respaldo `AUDITORIA_CHATS_MANUAL_VERSION`) no se pueden crear lotes.

### Criterio único de las auditorías con IA: el manual activo

Si el manual activo trae su propia rúbrica, **esa rúbrica es el criterio** de la Auditoría de chats y de la Auditoría CSAT. Al activar otro manual con la misma estructura cambia todo el criterio sin tocar código (`utils/auditoria_pauta.py` lo lee del texto):

- **Criterios y pesos**: tabla `| Código | Criterio | Chat | … |` con códigos tipo `R01` y pesos que suman 100 (se usa la columna «Chat»).
- **Verificaciones**: bloques `R01 Nombre` seguidos de líneas `- V1 …`, `- V2 …`. Cada verificación se evalúa por separado.
- **Resultados**: tabla con Cumple (1), Cumple parcialmente (0.5), Incumple (0), No aplica y No verificable.
- **Bandas**: tabla `Desde 95 hasta 100 | Excelente` … `Menos de 70 | Deficiente`, y la cobertura mínima («la cobertura alcanza 80%»).
- **Atribución CSAT**: tabla con «No fue culpa del agente» / «Sí fue culpa del agente» / «Dudoso», que la app traduce a SI / NO / TAL VEZ.

Con esa rúbrica:

- Los lotes nuevos de chats guardan la rúbrica dentro del lote (los ya creados no cambian si después se activa otro manual). La IA clasifica el chat y elige las secciones del caso (por ejemplo 6.x); luego evalúa cada verificación con la rúbrica, la puntuación y las instrucciones del manual, las reglas de chats y esas secciones (hasta 36.000 caracteres).
- La app calcula la nota como dice el manual: el peso de cada criterio se reparte entre sus verificaciones aplicables; nota = puntos / peso verificable; cobertura = peso verificable / peso aplicable. La banda y la cobertura mínima se deciden con los valores sin redondear. Si la cobertura no llega al mínimo o falta evidencia esencial, la nota queda **provisional** y no entra en promedios ni rankings; un incidente grave confirmado por una persona deja el chat en «Incumplimiento grave» sin tocar la nota.
- **Nombre opcional en chat** (regla `CHAT_NOMBRE_OPCIONAL`): la verificación que pide identificarse o presentarse con nombre (R01 V2) queda siempre «no aplica», con peso 0 y el motivo «en chat el nombre del agente no es obligatorio», aunque la IA o el revisor marquen otra cosa. Los incumplimientos y recomendaciones que reclaman el nombre se descartan. El saludo y la contextualización se siguen evaluando.
- **Primera respuesta en 5 minutos** (regla `CHAT_PRIMERA_RESPUESTA_5MIN`): la verificación de primera respuesta cumple si el agente respondió en menos de 5 minutos desde la asignación (`primera_respuesta_agente`). Si la IA la marca «parcial» o «incumple» con un tiempo menor, se corrige a «cumple» y se descartan los hallazgos y recomendaciones sobre la primera respuesta. Con 5 minutos o más, sin métrica, o si la IA la excluyó («no aplica»), se respeta lo que marcó la IA. El límite está en `PRIMERA_RESPUESTA_SEG`.
- La Auditoría CSAT decide cada negativo con la sección de atribución y las reglas de chats del manual (hasta 14.000 caracteres).
- El Panel de auditorías muestra el criterio activo (criterios, verificaciones, bandas y atribución). Los gráficos de chats no mezclan criterios: muestran uno solo (el activo por defecto) y un selector permite ver los lotes de otro (por ejemplo QA-1.1).

Si el manual activo no trae una rúbrica válida (tabla de criterios y bandas), **no se pueden crear lotes de chats**: la app no cae a QA-1.1 por una extracción fallida. QA-1.1 solo se usa si se elige expresamente al crear el lote desde código. La Auditoría CSAT sí sigue con estos criterios del equipo:

- `utils/auditoria_criterios_equipo.py` tiene los tiempos oficiales (primera respuesta < 300 s —responder a los 2 o 3 min no resta—; del manual: ≤ 180 s sin actualizar, seguimiento a los 5 min y cierre 10 min después) y las reglas del equipo (PMF, ladesk/crisp, no confirmar fallas, presentación flexible). Lo reciben la rúbrica QA-1.1 y la Auditoría CSAT, y el panel lo muestra.
- La Auditoría CSAT recibe además las secciones generales del manual activo (1.1.1, 1.1.3, 1.1.7) y las del motivo que se detecta en el comentario o la transcripción (hasta 12.000 caracteres). En Modo prueba no consulta Supabase y audita sin el manual. Cada período guarda la versión del manual que usó.
- Base de datos: ejecuta la última parte de `supabase_chat_audits.sql` (tabla `chat_audit_manual_versions`) y de `supabase_csat_audits.sql` (columna `manual_version`).

### Incidencias del sistema

En el Panel de auditorías (`/auditorias/`) se registran las fallas del sistema de cada día. Por ejemplo: «03/12, de 10:00 a 14:00, se cayó el He llegado».

- **Qué hace la IA:** al auditar chats con la rúbrica del manual y negativos de CSAT, recibe las incidencias del día local de cada conversación (zona horaria `CHATWOOT_TIMEZONE`). Si el problema del cliente vino de la falla, no se lo carga al agente: en chats, las verificaciones de resolución afectadas quedan en «no aplica»; en CSAT, el negativo queda como no atribuible. La IA cita la incidencia en su explicación.
- **Qué no cambia:** la incidencia **no autoriza al agente a confirmar la falla al cliente**. Si lo hace sin autorización, sigue siendo un incumplimiento. El resto de la conducta del agente se evalúa igual.
- **Desde cuándo vale:** para lo que se audite después de registrarla. Lo ya auditado no se recalcula.
- **Página del chat:** muestra qué incidencias se tuvieron en cuenta.
- **Tabla:** `audit_system_incidents`, que se crea con `supabase_audit_incidents.sql`. Si no existe o falla, las auditorías siguen sin incidencias y el Panel muestra un aviso.

### Llamadas de Multiadmin e informe PDF

- En los lotes QA-1.1 se traen **todas** las llamadas analizadas en Multiadmin (Análisis de llamadas) de los agentes del lote y en sus fechas, incluidas las de buzón de voz o sin conversación (quedan etiquetadas y se evalúan). El puntaje se muestra por separado: llamadas con conversación y buzón de voz, porque los buzones suelen puntuar 95–100 y taparían la atención real; los criterios más bajos salen de las llamadas con conversación. Se usa el mismo acceso de Multiadmin que Usuarios activos (`MULTIADMIN_ID_TOKEN` / `MULTIADMIN_REFRESH_TOKEN`); solo se lee, nunca se modifica nada en Multiadmin.
- Se trae un día por paso y luego el detalle de 15 llamadas por paso (rúbrica, coaching y puntos clave). No se guardan la transcripción, el audio ni el teléfono del cliente.
- Los agentes se emparejan por nombre (Chatwoot ↔ Multiadmin). Si un agente aparece con otro nombre en Multiadmin, la página del lote permite emparejarlo y lo guarda para siguientes lotes.
- Al terminar los chats, la IA resume las llamadas de cada agente (puntos fuertes, áreas de mejora, buzón de voz y recomendaciones con sus tickets): una petición a la IA por agente.
- Si Multiadmin falla, los chats siguen y las llamadas se pueden volver a traer con «Volver a traer las llamadas». Los lotes QA-1.1 anteriores tienen el botón «Traer llamadas».
- «Informe PDF» abre un informe con portada, resumen general, una página por agente (mensajes y llamadas) y anexos; «Descargar PDF» abre la impresión del navegador para «Guardar como PDF». Para usar el logo completo de la empresa, guarda el archivo como `static/informe-logo.svg`.
- `MULTIADMIN_ADMIN_API_URL` (opcional, por defecto `https://admin-api.compi.sh`).

### Exportar chats para una IA externa

Para auditar el histórico fuera de la herramienta, el script local escribe un Markdown por día con cada chat completo (agente asignado, fecha, bandeja, estado, etiquetas, mensajes, notas internas y eventos). Va anonimizado como lo que recibe la IA de la herramienta y sin datos del cliente. Solo lee Chatwoot; usa las variables `CHATWOOT_*` del `.env`. Si se corta, se corre otra vez con el mismo rango y sigue desde el primer día sin archivo.

```bash
python scripts/exportar_chats.py --desde 2026-11-01 --hasta 2026-11-30
python scripts/exportar_chats.py --desde 2025-01-01 --salida "D:/chats" --agentes 20,31 --bandejas 7
```

Por defecto los archivos quedan en `exportacion_chats/`, que git ignora.

## Auditoría CSAT

`/auditoria-csat` trae las encuestas CSAT de Chatwoot de un período, la IA propone si cada negativo (1–2) es atribuible al agente y una persona confirma o corrige. El CSAT ajustado solo descuenta los negativos con decisión confirmada «No fue culpa del agente».

Puesta en marcha:

1. Ejecuta `supabase_csat_audits.sql` en el editor SQL de Supabase (crea `csat_audit_periods` y `csat_audit_negatives`).
2. Usa las variables que ya existen: `CHATWOOT_BASE_URL`, `CHATWOOT_ACCOUNT_ID`, `CHATWOOT_API_ACCESS_TOKEN`, `CHATWOOT_TIMEZONE`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` y la IA de la Auditoría de chats (`AUDITORIA_CHATS_AI_*`). La única variable propia es `CSAT_AI_MAX_CASES` (opcional).

Flujo en 4 pasos (la pantalla marca en qué paso vas): **1. Encuestas** (traer el período), **2. La IA revisa**, **3. Tú confirmas** y **4. Resultado** (CSAT real contra CSAT ajustado y descargas).

Cómo funciona:

- **Fichas**: cada negativo es una ficha con la calificación, el comentario del cliente, la propuesta de la IA en lenguaje claro y tres botones con palabras: «No fue culpa del agente», «Sí fue culpa del agente» y «Dudoso». Cada clic se guarda al instante y la ficha pasa a un resumen («Confirmado: …») con «Cambiar decisión» para reabrirla; el motivo y la nota se envían junto con la decisión. Las pestañas filtran las fichas por estado (pendientes, confirmadas, todas).
- **Traer de Chatwoot**: elige el período (Semana pasada, Esta semana, Últimos 7 días, Mes pasado, Este mes o Personalizado con fecha inicio y fin) y pulsa «Traer encuestas de Chatwoot». «Hoy» se toma en `CHATWOOT_TIMEZONE`.
- **Guardado automático**: fuera del modo prueba, el período se guarda en Supabase al traerlo y en cada acción (guardar decisiones, auditar con IA, aceptar propuestas). Solo se guardan el resumen y los negativos con su decisión; no se guardan transcripciones ni datos de contacto. Los períodos con fecha fin de hace más de 12 semanas se borran al guardar.
- **Re-traer un período ya guardado** actualiza los conteos desde Chatwoot, conserva las decisiones de los negativos que siguen siéndolo y borra los que ya no vuelven o subieron a 3+.
- **Auditorías guardadas**: la lista muestra período, CSAT real, ajustado y pendientes. «Abrir» vuelve a traer el período de Chatwoot y aplica las decisiones guardadas.
- **Modo prueba (no se guarda)**: todo funciona igual, pero el estado vive solo en el almacenamiento temporal de 24 h y nunca toca Supabase. La pantalla muestra «Modo prueba — nada de esto se guarda». En Vercel ese estado temporal puede perderse entre peticiones.
- **Ver conversación**: cada negativo abre la conversación traída en vivo de Chatwoot, anonimizada y sin guardarla, con enlace «Abrir en Chatwoot». Al auditar con IA, la conversación se trae solo para los negativos de cada tanda (`CSAT_AI_MAX_CASES`).
- Si Supabase no está configurado, la pantalla sigue funcionando: usa el modo prueba o el CSV.
- **Cargar CSV manualmente** sigue disponible como opción secundaria; ese modo no se guarda.

## Incidencias de chats

`/incidencias-chats` revisa los chats de Chatwoot de un rango de fechas (máximo 72 horas, por pasos) y detecta incidencias de atención (sin atención, cierre sin responder, cliente ignorado, primera respuesta tardía, espera larga, CSAT bajo) y reportes del cliente (cobros, fallas de la app, no recibido, acceso a la cuenta, reclamo formal, frustración). Resultado en dos tablas, con filtros y exportación a CSV.

Puesta en marcha:

1. Ejecuta `supabase_chat_incidents.sql` una sola vez en el editor SQL de Supabase.
2. Usa las variables que ya existen de Chatwoot y Supabase. La única variable propia es `INCIDENCIAS_CHATS_AI_CUPO_DIARIO` (opcional, 10 por defecto).

Cómo funciona:

- **Reglas y umbrales**: se editan en `utils/incidencias_chats_reglas.py` (por ejemplo `PRIMERA_RESPUESTA_MAX`, `ESPERA_MAX`, `IGNORADO_MENSAJES`, `IGNORADO_SEGUNDOS`, `SIN_ATENCION_ESPERA`, `CSAT_BAJO_MAX`). Al cambiarlos, sube `REGLAS_VERSION`.
- **Los diccionarios son un borrador**: las frases de `CATEGORIAS_CLIENTE` y `FRASES_FRUSTRACION` hay que validarlas con chats reales y ajustarlas.
- **Confirmación con IA (opcional)**: confirma las incidencias dudosas. Comparte proveedor y claves con la Auditoría de chats (`AUDITORIA_CHATS_AI_*`), pero tiene su propio cupo diario (`INCIDENCIAS_CHATS_AI_CUPO_DIARIO`). Sin clave, la IA queda desactivada.
- **Modo prueba (no se guarda)**: limita el rango a 12 horas y 20 chats y no escribe en Supabase. Úsalo mientras el `.env` local apunte a producción. Corre en una sola petición: se detiene a los 40 s y muestra lo evaluado hasta ahí («acorta el rango»); el CSAT se lee con solo 2 páginas, así que en rangos con muchas encuestas la regla CSAT bajo puede quedar incompleta.
- **Decisiones**: «Atendida» y «No es incidencia» (guardada como `falso_positivo`) se guardan por conversación; servirán para entrenar un modelo más adelante.

## NPS por sistema

`/nps-sistemas/` muestra el NPS semanal de los 8 sistemas del multiadmin (Compinche, Paripe, Ready4Drive, Complice, Camarada, Secuaz, Chispita y OffersFlow) y la lista de detractores (puntaje de 0 a 6) para darles seguimiento.

La herramienta se organiza en cuatro pestañas, siguiendo el ciclo de gestión del NPS:

- **Resumen** (`/nps-sistemas/`): NPS general con el cambio en puntos frente al periodo anterior de la misma duración, reparto de promotores, pasivos y detractores, tabla por sistema y tendencia semanal. El cambio solo se muestra cuando ambos periodos tienen al menos 5 respuestas.
- **Seguimiento de detractores** (`/nps-sistemas/detractores`): el ciclo interno. Estados: Por contactar, Sin respuesta (se llamó y no contestó), Contactado y Resuelto (el usuario confirmó que su problema quedó solucionado). Cada detractor por contactar muestra cuánto falta para el plazo de 48 h o desde cuándo está fuera de plazo. Guardar una fila no recarga la página: la lista se queda donde está.
- **Cambiar varios a la vez**: cada fila tiene una casilla (y la cabecera «Seleccionar todos»; Shift + clic marca un tramo). La barra sobre la lista pasa todos los marcados al mismo estado; si se escribe un responsable lo reemplaza y la nota se suma a la de cada caso. Pide confirmación antes de guardar.
- **Llamadas**: «Crear lista en Google Sheets» arma la hoja de llamadas con las columnas de Usuarios a Sheets más «Comentarios y recomendaciones del usuario», donde el agente anota lo que dijo el usuario. Luego se descarga esa hoja como CSV y se carga en «Cargar lo que pasó en las llamadas»: cada teléfono se cruza con los detractores desde la fecha más antigua de las Notas de la hoja hasta hoy, en todos los sistemas, sin depender del periodo elegido en pantalla (así se puede cargar días después de armar la lista). El cruce es por los últimos 10 dígitos y, si la Nota lo dice, por sistema y fecha. Contesto marcado → Contactado; sin contestar pero con comentario o SMS → Sin respuesta; el comentario (esa columna, o cualquiera que empiece por «Respuesta» o «Comentario») queda como nota y el Agente como responsable. Nunca devuelve un caso atrás; a los casos que ya estaban con una nota genérica de una carga anterior se les completa la nota con lo que dijo el usuario. Avisa qué teléfonos no encontró.
- **Voz del usuario** (`/nps-sistemas/comentarios`): el ciclo externo. Comentarios por puntaje y sugerencias para revisar y escalar a Gerencia o Dev.
- **Informes** (`/nps-sistemas/informes`): el informe ejecutivo con IA y su criterio.

Puesta en marcha:

1. Ejecuta `supabase_nps_followups.sql` en el editor SQL de Supabase. Si la tabla ya existía, vuelve a ejecutarlo para habilitar el estado «Sin respuesta» (`no_contesto`).
2. No hay variables nuevas. Usa los tokens de Multiadmin (`MULTIADMIN_*`, con `MULTIADMIN_ADMIN_API_URL` opcional) y las de Supabase que ya existen.

Cómo funciona:

- **Periodo y sistemas**: las pestañas comparten el mismo selector, que se conserva al cambiar de pestaña: fechas Desde/Hasta (máximo 180 días), atajos (últimas 4/8/12 semanas, este mes, mes anterior) y casillas de sistemas (sin marcar = los 8). Solo se consultan los sistemas elegidos. El informe admite además el tipo «Personalizado», que se compara con el periodo anterior de la misma duración; si `nps_ai_reports` ya existía, vuelve a ejecutar `supabase_nps_ai.sql` para que acepte ese tipo.
- **Lectura en vivo**: cada carga consulta en paralelo `GET /projects/<clave>/nps` de cada sistema, con un timeout de 20 s por sistema. Si un sistema falla, se muestra un aviso en su fila y el resto se ve normal. Complice (`veho`) no acepta fechas, así que se filtra del lado de la app.
- **Cálculo**: usa las mismas escalas que el multiadmin. Promotor es 9–10, pasivo 7–8 y detractor 0–6. NPS = % promotores − % detractores. Las semanas van de lunes a domingo en hora de Nueva York. Las celdas con menos de 5 respuestas se ven en gris.
- **Seguimiento**: en Supabase (`nps_followups`) solo se guardan el estado (pendiente, sin respuesta, contactado o resuelto), la nota, quién lo atendió y una copia del detractor.
- **Modo prueba**: el NPS es real, pero el seguimiento se guarda solo en memoria. Úsalo mientras el `.env` local apunte a producción.

### Sugerencias de los usuarios

En Comentarios, la pestaña **Sugerencias** muestra los comentarios de cualquier puntaje que proponen o piden algo. Se detectan con una lista de frases («deberían», «sería bueno», «me gustaría», «agreguen»…) en `utils/nps_sugerencias.py`, y cualquier comentario se puede marcar a mano con «Es sugerencia». Cada una se revisa con un estado (nueva, revisada, escalada o descartada), un resumen, una nota y la opción de escalar a **Gerencia** y/o **Dev**. La página «Sugerencias escaladas» (`/nps-sistemas/sugerencias/escaladas`) arma un documento imprimible o CSV por destino para entregarlo a mano: Dev incluye teléfonos y Gerencia no. Ejecuta `supabase_nps_suggestions.sql` una vez; en Modo prueba se guarda en memoria. El informe con IA agrega la sección «Sugerencias de los usuarios».

### Informe ejecutivo con IA

En la pestaña **Informes** de NPS (`/nps-sistemas/informes`) se genera un informe para dirección, semanal, mensual o personalizado. Cada informe queda guardado y se descarga en PDF desde su página imprimible (`/nps-sistemas/informes/<id>`).

Puesta en marcha:

1. Ejecuta `supabase_nps_ai.sql` una sola vez en el editor SQL de Supabase. Crea las tablas `nps_ai_criteria` y `nps_ai_reports`.
2. Usa la misma conexión de IA que las auditorías: `AUDITORIA_CHATS_AI_BASE_URL`, `AUDITORIA_CHATS_AI_API_KEY`, `AUDITORIA_CHATS_AI_MODEL` y, si existe, `AUDITORIA_CHATS_AI_MODEL_RESPALDO` (por ejemplo, Gemini vía `https://generativelanguage.googleapis.com/v1beta/openai`). No hay variables nuevas. Solo se comparte la conexión: las instrucciones son el criterio de NPS, nunca el manual ni los criterios de la auditoría de chats, y no consume el cupo `AUDITORIA_CHATS_AI_CUPO_DIARIO`.

Cómo funciona:

- **Criterio** (`/nps-sistemas/criterio`): es el texto que sigue la IA al evaluar. Cada vez que se guarda se crea una versión nueva, que queda activa, y se puede volver a activar una anterior. Mientras no haya versiones se usa el criterio base de `utils/nps_informe.py`. Cada informe registra con qué versión se hizo.
- **Números y texto**: la app calcula el NPS del periodo, del periodo anterior y la tendencia (8 semanas o 6 meses). La IA solo redacta el resumen, el estado de cada sistema, los riesgos, los temas de los detractores y las recomendaciones, en una sola llamada con respuesta JSON. Si el modelo principal responde con límite de uso, se prueba una vez con el modelo de respaldo.
- **Privacidad**: a la IA se envían hasta 400 comentarios del periodo (primero los de detractores), recortados a 300 caracteres, sin nombres y con correos y teléfonos ocultos.
- **Modo prueba**: llama a la IA de verdad, pero el informe y las versiones del criterio se guardan solo en memoria.
- **Estructura**: encabezado e índice, 1) resumen ejecutivo, 2) NPS por sistema (con la lectura de la IA), 3) tendencia, 4) riesgos y recomendaciones, 5) qué dicen los usuarios (quejas y sugerencias agrupadas). El PDF fluye de corrido; solo el anexo empieza en hoja nueva.
- **Anexo**: todas las respuestas del periodo, por sistema. Los comentarios van separados en puntaje bajo (0–7) y alto (8–10). Las respuestas sin comentario van agrupadas por puntaje, con su cantidad y teléfonos. Incluye el teléfono del usuario, no su nombre. Los informes generados antes se siguen viendo con su anexo anterior.

## Usuarios a Sheets: regiones aprendidas

La zona horaria de cada región de Amazon Flex sale primero de la lista fija `REGION_TIMEZONE_MAP` (en `tools/usuarios_a_sheets.py`). Las regiones que esa lista no reconoce se aprenden solas:

1. Ejecuta `supabase_regiones_timezone.sql` una sola vez en el editor SQL de Supabase.
2. Usa las variables que ya existen: `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` y la IA de la Auditoría de chats (`AUDITORIA_CHATS_AI_*`). No hay variables nuevas.

- **Cómo aprende**: al analizar un CSV (o al mandar detractores de NPS a Sheets), las regiones que quedan «Sin asignar» se buscan en la tabla `regiones_timezone`. Las que tampoco están se le preguntan a la IA en una sola consulta (hasta 80 por análisis) y se guardan como pendientes de revisión, así no se vuelve a consultar.
- **Revisión** (`/usuarios-a-sheets/regiones`): lista las regiones aprendidas. Al guardar una zona queda revisada y la IA no la vuelve a cambiar. «desconocida» deja la región «Sin asignar».
- **Qué no se manda a la IA**: regiones vacías, números e IDs (Amazon Flex a veces exporta la región así).
- **Si algo falla** (sin tabla, sin Supabase o límite de la IA), la región queda «Sin asignar» y la herramienta sigue funcionando.
- **Modo prueba de NPS**: usa solo la lista fija; no lee ni escribe en Supabase.

## Listas en Sheets

1. Ejecuta `supabase_listas_sheets.sql` una sola vez en el editor SQL de Supabase (usa las mismas `SUPABASE_URL` y `SUPABASE_SERVICE_ROLE_KEY`; no hay variables nuevas). Sin la tabla, la página abre con un aviso y no guarda nada.

- En `/listas-sheets` se pegan a mano los links de los Google Sheets que usa el equipo, con nombre, responsable, estado (Pendiente, En uso, Terminada, Archivada) y nota. No se borra: se archiva. Las Pendientes o En uso sin cambios en más de 7 días salen como «Olvidada».
- **La página es pública**: cualquiera con la URL de la consola ve los links. No pegues listas con teléfonos de clientes que estén abiertas a cualquiera con el enlace.

## Análisis de datos

`/analisis-datos` (grupo Datos): subes hasta 5 archivos (4 MB en total, el límite práctico de Vercel) y la IA devuelve un análisis en secciones: resumen, respuesta a tu pregunta, hallazgos, calidad de los datos, conclusiones y recomendaciones. Se puede copiar o descargar en `.md`.

- **Formatos:** CSV/TSV y XLSX se tratan como tablas (cada hoja por separado; XLSX necesita `openpyxl`, ya en `requirements.txt`); de DOCX, PDF y TXT se extrae el texto. Los `.doc` antiguos se rechazan con un aviso para guardarlos como `.docx`; los PDF escaneados no tienen texto extraíble.
- **Cifras exactas:** el servidor calcula con pandas el perfil de cada tabla (filas, duplicados, vacíos —las celdas con solo espacios cuentan como vacías—, tipo número/fecha/duración/sí-no/texto, mín/máx/promedio/mediana/suma, valores frecuentes, rango de fechas; entiende «4,5», «1.234,50», «1,234.50» y columnas con miles «1,234») y la IA recibe ese perfil (sin las columnas vacías), los cruces entre columnas de categorías y 30 filas de muestra (ninguna si hay notas), con un tope de 60.000 caracteres. El perfil se muestra debajo para verificar.
- **Dos pasos:** con notas, la IA primero solo clasifica, el servidor cuenta y después la IA redacta con los totales ya cerrados (2 o 3 consultas por análisis). Cada paso va en su propia petición, `/analisis-datos/clasificar` y `/analisis-datos/redactar`, para que cada uno tenga sus 50 s, y al final `/analisis-datos` muestra el resultado; sin JavaScript todo va en esa última. Si un paso falla por algo pasajero (saturación, tiempo, límite por minuto, respuesta mal formada) la página lo reintenta sola hasta 4 veces, con espera, y muestra el motivo por modelo; en los reintentos se alterna el modelo que va primero, con todo el tiempo. El navegador solo reenvía lo que dijo la IA: las cantidades se cuentan siempre en el servidor desde los archivos. Con modelo de respaldo, el principal usa el 60 % del tiempo en el primer intento. Si la redacción falla se muestran las notas clasificadas, sin informe. Las frases con cifras que no están en los datos se avisan en la página. Los indicadores muestran su criterio, nunca salen de la columna de agentes y, si no hay columna útil, salen de los temas de las notas.
- **Notas:** las columnas de notas, observaciones o comentarios (por nombre o por ser texto largo) se envían completas a la IA, agrupadas si se repiten. La IA dice a qué tema pertenece cada nota y `utils/analisis_notas.py` cuenta y calcula los porcentajes repartiendo los registros por una columna (por ejemplo, contestó sí/no). Si esa columna falta o está vacía, se separa a quienes contestaron según las notas y se avisa. Los temas de cada grupo suman siempre el total: si la IA deja notas fuera se le consultan en una segunda llamada corta (si queda tiempo) y, si aun así falta alguna, se cita textual; los registros sin nota se explican con lo que consta en las demás columnas. Una segunda nota (por ejemplo «Nota 2», de quien vuelve a llamar en inglés) se lee junto a la primera y manda sobre ella; mientras no exista, el caso sale como pendiente de segunda llamada. Si las notas no entran en el tope se avisa y los porcentajes se calculan solo sobre las filas leídas.
- **Desglose por motivo:** el informe lista los teléfonos de cada tema tal como están en el archivo (los CSV conservan el «+» y los ceros iniciales). La columna se reconoce por su nombre (teléfono, phone, celular, móvil, WhatsApp, número) o por valores con formato +61…; si no hay, la sección no sale. En los análisis con notas, la columna de teléfonos no se envía a la IA: el servidor cruza cada tema con sus filas.
- **Tono:** el prompt pide atribuir la falta de respuesta a la baja receptividad de los usuarios, no al desempeño de los agentes (`INSTRUCCIONES_TONO` en `utils/analisis_datos.py`).
- **IA:** usa la misma conexión que la Auditoría de chats (`AUDITORIA_CHATS_AI_BASE_URL`, `AUDITORIA_CHATS_AI_API_KEY`, `AUDITORIA_CHATS_AI_MODEL`, `AUDITORIA_CHATS_AI_MODEL_RESPALDO`, `AUDITORIA_CHATS_AI_RAZONAMIENTO`, por defecto `low`), así que comparte su cupo diario del proveedor; no se envían el manual ni los criterios de auditoría. Si el modelo principal está saturado o sin cupo se prueba el de respaldo cuando queda tiempo dentro de los 60 s de Vercel. Sin IA, la página muestra igual el perfil.
- **Informe ejecutivo:** con el análisis hecho, «Ver informe ejecutivo» abre en otra pestaña un informe para gerencia (conclusión ejecutiva, indicadores clave, hallazgos de las notas, hallazgos, riesgos, recomendaciones y anexo sin columnas vacías) con el estilo de los informes de NPS y CSAT; «Descargar PDF» abre la impresión del navegador y propone un nombre único (archivo analizado, fecha y hora). No se guarda: el JSON del análisis viaja en un formulario oculto a `POST /analisis-datos/informe`, que lo valida (máx. 2 MB).
- **Límites:** el navegador avisa antes de enviar si se pasan los 5 archivos o los 4 MB; en el servidor, los `.docx`/`.xlsx` que descomprimidos superan 50 MB se rechazan.
- **Sin persistencia:** no se guarda nada.

## Limitaciones conocidas

- `usuarios_a_sheets` y `auditoria_salientes` guardan estado temporal firmado. Si el estado es pequeño, viaja inline; si crece, se apoya en almacenamiento temporal del runtime.
- `auditoria_csat` guarda su análisis temporal en almacenamiento efímero del runtime.
- `auditoria_csat` puede auditar negativas pendientes con IA con la misma IA que la Auditoría de chats (`AUDITORIA_CHATS_AI_API_KEY`, `AUDITORIA_CHATS_AI_BASE_URL`, `AUDITORIA_CHATS_AI_MODEL` y, si existe, `AUDITORIA_CHATS_AI_MODEL_RESPALDO`). En modo Chatwoot la IA lee la conversación traída de Chatwoot; con CSV usa la transcripción del CSV cuando existe y, si solo trae un link privado, audita con el comentario disponible.
- `informe_semanal_cs` genera informes con Gemini si `GEMINI_API_KEY` está configurada y `WEEKLY_REPORT_AI_PROVIDER=gemini`. También puede usar OpenAI u Ollama. Si no hay proveedor de IA, devuelve una base editable con las secciones obligatorias. En esta V1 extrae texto de PDF, TXT, Markdown, CSV, JSON y logs; imágenes y hojas de cálculo quedan marcadas como recibidas sin extracción.
- Ollama local no corre dentro de Vercel ni puede usar el `127.0.0.1` de una computadora personal desde producción. Para Vercel, usa OpenAI u otro proveedor cloud, o expón un servidor Ollama propio con URL segura y accesible desde Vercel.
- `usuarios_activos` puede consultar la API nueva de Multiadmin si hay token o credenciales configuradas; sin esas variables cae al endpoint Lambda legado. El diagnóstico de promo de Compinche y los datos completos de Multiadmin dependen de credenciales/tokens.
- El repo contiene una carpeta `tools/trash/` con scripts archivados que no forman parte del runtime activo.
- Las variables y dependencias asociadas a `Paripe` quedaron fuera de la documentación del runtime activo; hoy solo viven en scripts archivados dentro de `tools/trash/`.

## Auditoría IA de llamadas

- Sirve para que shift leaders y managers revisen a mano si la IA del Análisis de llamadas de Multiadmin puntúa bien.
- Se elige un rango de fechas (máximo 31 días, en `CHATWOOT_TIMEZONE`) y una cantidad de llamadas (1 a 100, por defecto 50). La herramienta hace un sorteo simple entre todas las llamadas del rango, sin importar el agente.
- Se excluyen buzones de voz, llamadas de menos de 60 segundos y llamadas cuyo detalle no trae rúbrica.
- Crea un Google Sheet con una fila por ticket en la pestaña «Auditoría»: ticket, agente, fecha, duración, tipo, motivo, `Nota IA %` y `Valoración IA` (Bien/Neutral/Mal calculada con la nota), y columnas para el revisor: `Valoración revisor` y `¿La IA auditó bien?` (Bien/Neutral/Mal en verde, amarillo y rojo), `Comentario` y `Revisor` (desplegable con los grupos «Shift Leaders» y «Admin» de Turnos de trabajo, sin las cuentas que tienen «Compinche» o «Admin» en el nombre; cada quien elige su nombre en las llamadas que revisará).
- La pestaña «Resumen» cuenta los tickets en Bien/Neutral/Mal según la IA y según el revisor (con gráfica), cuántos tickets quedaron en Bien/Neutral/Mal en «¿La IA auditó bien?» y cuántos tiene asignados cada uno. Los rangos son editables ahí mismo (celdas B9 y B10, por defecto Bien desde 85 % y Neutral desde 75 %); los valores por defecto están en `BIEN_DESDE` y `NEUTRAL_DESDE` de `utils/auditoria_ia_llamadas.py`.
- «Detalle IA» trae el desglose por criterio de la rúbrica (peso, nota y justificación) y «Coaching IA» el coaching de cada llamada; ambas son solo de consulta.
- «Asignado a» (opcional) asigna toda la muestra a una persona: va en el nombre del Sheet y prellena la columna `Revisor`.
- Solo lee Multiadmin; la app no guarda los resultados de la revisión. Siempre se puede descargar el CSV.

### Publicar el Apps Script (una sola vez)

1. En [script.google.com](https://script.google.com) crea un proyecto nuevo y pega `apps_script/auditoria_ia_llamadas.gs`. Si luego cambia el script, pega la versión nueva y en Implementar → Gestionar implementaciones → editar elige «Nueva versión»: la URL `/exec` se mantiene.
2. En Configuración del proyecto → Propiedades del script agrega `WEBHOOK_TOKEN` (un texto largo aleatorio) y, si quieres, `CARPETA_ID` con el ID de la carpeta de Drive donde se guardarán los Sheets.
3. Implementar → Nueva implementación → App web, «Ejecutar como: Yo» y «Quién tiene acceso: Cualquier usuario». Autoriza los permisos.
4. Copia la URL terminada en `/exec` en `AUDITORIA_IA_LLAMADAS_WEBHOOK_URL` y el mismo token en `AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN` (local y en Vercel).

## Auditoría de salientes

- La herramienta espera un CSV ya filtrado a llamadas salientes.
- Agrupa casos por agente, número normalizado y una ventana de `10 minutos` desde la primera llamada.
- Una llamada se considera contestada si trae fecha de contestación (`dateAnswered` o alias equivalente) o si dura más de `75 segundos`.
- Desde el segundo intento, una duración entre `15` y `75 segundos` se marca como voicemail probable y cuenta como cumplimiento completo.
- El segundo intento sin voicemail cuenta como cumplimiento solo si dura entre el mínimo configurable en pantalla y `14 segundos`; el mínimo por defecto es `10 segundos`.
- Filas con agente, número, fecha o duración insuficiente quedan como `No auditable` y no entran en el denominador del cumplimiento.
- Duplicados exactos por agente, número, fecha, duración y `TicketId` quedan como `No auditable` para evitar falsos segundos intentos.
- La pantalla muestra reconciliación de filas recibidas, filas válidas usadas, duplicados, no auditables y casos finales. También permite descargar la reconciliación y los casos no auditables.
- La pantalla marca alertas de casos raros cuando un agente llama más de `3` veces al mismo número dentro de `10 minutos`.
- Si faltan columnas opcionales como `TicketId` o fecha de contestación, la herramienta advierte que la trazabilidad o la clasificación tendrá menos evidencia.
- La asignación de turno usa coincidencia exacta de nombre y luego coincidencias flexibles por primer nombre/prefijo según la configuración de turnos. Un agente conocido que está en Sin turno (o en un turno oculto) queda «Sin asignar» y no hereda el turno de otro con el mismo primer nombre.

## Turnos de trabajo

- La lista de agentes viene de Chatwoot (`CHATWOOT_*`, solo lectura). Cada agente se identifica por su ID de Chatwoot (`cw:<id>`). El botón «Sincronizar con Chatwoot» agrega los agentes nuevos en Sin turno y marca «Fuera de Chatwoot» a los que ya no están; esos conservan su turno hasta que se pulsa «Quitar».
- La pantalla es una sola tabla: selector de turno y casilla «Reportes» por agente, filtros (Sin turno, Nuevos, Fuera de Chatwoot), buscador y un botón «Guardar cambios» que guarda todo junto.
- Los turnos se pueden ocultar o mostrar, pero no renombrar: los horarios y metas de los reportes dependen de sus nombres. Un turno oculto no aparece en el selector ni en los reportes.
- Migración única: mientras el estado guardado sea el anterior (versión 1), la pantalla muestra «Migrar a Chatwoot» con una vista previa (migrados, conservados fuera de Chatwoot, descartados). Al confirmar se guarda un respaldo completo en la fila `main-backup-v1` de `work_shift_state` (o `turnos_trabajo.backup-v1.json` junto al store local).
- Ya no existe la importación de `agents.csv` ni «Vaciar lista», y los CSV del reporte de agentes ya no crean agentes. No hay variables de entorno nuevas.

## Reporte de agentes con Chatwoot

- El botón "Buscar stats diarias" consulta Chatwoot desde el backend usando `CHATWOOT_API_ACCESS_TOKEN`; el token no se expone al frontend.
- La consulta usa el rango completo de la fecha seleccionada según `CHATWOOT_TIMEZONE`.
- La integración usa el reporte de voz de Chatwoot/Chatpatch: `GET /custom/api/v1/accounts/:account_id/call_stats`.
- En pantalla y en las descargas se muestran como «Llamadas entrantes», «Llamadas salientes», «Llamadas perdidas», «Minutos entrantes» y «Minutos salientes» (`ETIQUETAS_COLUMNAS` en `tools/reporte_agentes.py`); internamente se mantienen los nombres cortos.
- En la tabla existente, `Llamadas` corresponde a contestadas + perdidas, `Salientes` a llamadas salientes, `Perdidas` a llamadas perdidas, `Mins llamadas` a minutos entrantes y `Mins salientes` a minutos salientes.
- El flujo manual por CSV se mantiene como respaldo.

## SLA de agentes

- En `/sla-agentes` se consulta en vivo el cumplimiento de la política de SLA de Chatwoot por agente, con período (hoy, ayer, últimos 6 meses o rango de hasta 185 días, hora de Venezuela) y filtro por turno. No guarda nada. Solo cuentan los turnos Mañana, Tarde, Noche y Shift Leaders (`TURNOS`), y cada agente recibe una ponderación de 1 a 5 según su % SLA (`ESCALA`). El máximo (`MAX_DIAS` en `utils/sla_agentes.py`) mantiene la consulta por debajo de los 60 s de `vercel.json`; lo leído se conserva 10 minutos en memoria para el Excel y los reintentos. Chatwoot registra el SLA desde el 10 de agosto de 2026.
- La descarga en Excel trae el SLA por agente y los chats incumplidos con enlace a Chatwoot, sin datos del cliente.
- Usa las mismas variables `CHATWOOT_*`; no hay variables de entorno nuevas.

## Límites de CSV

- Los CSV subidos se validan antes de procesarse con pandas.
- Límite actual del CSV ya leído: `25 MB`.
- En auditoría de salientes, el navegador comprime automáticamente CSV grandes antes de enviarlos a Vercel. También se aceptan archivos `.csv.gz`.
- Si el archivo descomprimido supera ese tamaño, la app devuelve un error funcional antes de intentar procesarlo.

## Límite total de subida

- `MAX_CONTENT_LENGTH` limita el tamaño total de cada petición (archivos + campos del formulario). Valor por defecto: `52428800` bytes (50 MB), suficiente para los límites por archivo de CSV (25 MB) e Informe Semanal CS (40 MB).
- Si se supera, Flask responde `413` con un mensaje en español: una página de error en las vistas HTML y `{"success": false, "error": "..."}` en las rutas JSON.
- En Vercel la plataforma aplica además su propio límite de cuerpo de petición (unos 4,5 MB en funciones serverless), que se aplica antes de llegar a Flask; por eso la auditoría de salientes comprime los CSV en el navegador.
