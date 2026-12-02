# AI Routing Diagnostic Kit

Kit local para clasificar solicitudes y evaluar un conjunto de casos de ejemplo. Esta rama conserva el clasificador CLI v0.1 y añade una primera fase de la Suite Enterprise en Django. Ollama se configura localmente por defecto; la Suite Enterprise todavía no integra proveedores cloud, buzones ni despacho.

## Contenido

```text
01_harness/
  eval_harness.py
  golden_set.jsonl
  test_eval_harness.py
02_clasificador/
  email_classifier.py
  test_email_classifier.py
enterprise/
  aplicación Django, modelos, servicios, migraciones, UI y pruebas
manage.py
03_documentacion/
  architecture_md.md
  contract.md
  roadmap.md
  Local Gatekeeper — Routing de IA en entornos regulados_ES.pdf
  Local Gatekeeper — AI Routing in Regulated Environments_EN.pdf
.env.example
.gitignore
license.md
requirements.txt
run_demo.bat
run_demo.sh
```

El CLI escribe `02_clasificador/results.jsonl` y mantiene una caché SQLite en `02_clasificador/gatekeeper_cache.db`. La Suite Enterprise utiliza por defecto `enterprise/local.sqlite3`. Son almacenes distintos y locales; las credenciales de la bóveda Enterprise no se guardan en esas bases de datos.

## Requisitos y configuración

- Python 3.10+ y las dependencias declaradas en `requirements.txt` (`requests`, `python-dotenv`, Django y `keyring`). pip selecciona una versión de Django compatible con el Python instalado.
- Ollama instalado y en ejecución para los casos que necesiten inferencia del modelo.
- El modelo configurado por defecto en `.env.example` es `qwen2.5:1.5b`. Descárgalo con `ollama pull qwen2.5:1.5b`.
- Para usar la bóveda en Linux se necesita un servicio Secret Service disponible y desbloqueado en la sesión. La bóveda falla cerrada si no encuentra un backend nativo admitido.

Desde la raíz del proyecto, prepara el entorno e instala las dependencias:

```bash
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS / Linux:
source venv/bin/activate
python -m pip install -r requirements.txt
```

El clasificador lee su configuración de `02_clasificador/.env`. Los lanzadores crean ese archivo copiando el `.env.example` de la raíz únicamente si todavía no existe; no sobrescriben configuración local. También puedes copiarlo manualmente:

```bash
# macOS / Linux:
cp .env.example 02_clasificador/.env
# Windows (cmd):
copy .env.example 02_clasificador\.env
```

Variables disponibles:

| Variable | Valor de ejemplo | Uso |
| --- | --- | --- |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Endpoint Ollama del CLI; Enterprise solo acepta `localhost` literal o una IP loopback. |
| `OLLAMA_MODEL` | `qwen2.5:1.5b` | Modelo Ollama utilizado para inferencia. |
| `OLLAMA_TIMEOUT` | `120` | Tiempo máximo de espera, en segundos. |
| `CONFIDENCE_THRESHOLD` | `65` | Umbral de confianza usado por las reglas de escalado internas. |
| `IMAP_HOST`, `IMAP_PORT`, `IMAP_USER`, `IMAP_PASSWORD`, `IMAP_FOLDER`, `IMAP_LIMIT` | Servidor y credenciales de ejemplo | Acceso opcional al buzón para el modo `--live`; configura credenciales reales solo en el `.env` local. |

`02_clasificador/.env` es una configuración local ignorada por Git, no una bóveda cifrada. En particular, el CLI actual lee `IMAP_PASSWORD` desde ese archivo en texto claro; no uses credenciales de un buzón real en un entorno compartido ni asumas que esta contraseña ya está protegida por la bóveda Enterprise. Esta integración todavía debe migrarse a un almacén seguro.

## Ejecución

Desde cualquier directorio se pueden invocar los lanzadores por su ruta. Ambos operan sobre los archivos de este proyecto, copian la configuración local solo si falta y devuelven un código de error si falla el clasificador o el harness.

```bash
# macOS / Linux
bash "/ruta/AI Routing Diagnostic Kit/run_demo.sh"

# Windows (cmd)
"H:\ruta\AI Routing Diagnostic Kit\run_demo.bat"
```

También puedes ejecutar cada fase desde la raíz:

```bash
# Clasificar el Golden Set con Ollama
python 02_clasificador/email_classifier.py --golden

# Evaluar los resultados existentes; no genera resultados simulados
python 01_harness/eval_harness.py

# Leer hasta IMAP_LIMIT mensajes del buzón configurado (solo con datos autorizados)
python 02_clasificador/email_classifier.py --live
```

El clasificador admite `--golden`, `--live` y `--no-cache`. Si no se especifica ninguno, usa `--golden`. `--golden` procesa `01_harness/golden_set.jsonl`; `--live` accede por IMAP sobre SSL al buzón configurado en `02_clasificador/.env`. El acceso IMAP actual selecciona la carpeta en modo lectura-escritura y solicita los mensajes con `RFC822`; según el servidor, esto puede marcarlos como leídos. Comprueba el comportamiento con una cuenta de prueba antes de usar cualquier buzón operativo.

`--no-cache` omite la lectura de resultados previos, pero las clasificaciones nuevas se siguen escribiendo en la caché SQLite. El harness requiere `02_clasificador/results.jsonl` y rechaza resultados con IDs ausentes, duplicados o ajenos al Golden Set. El lanzador ejecuta el clasificador sobre el Golden Set y luego el harness; no inicia Django ni conecta el modo IMAP.

Pruebas unitarias y de regresión:

```bash
python -m unittest discover -s 01_harness -p "test_*.py"
python -m unittest discover -s 02_clasificador -p "test_*.py"
```

## Alcance y límites

- No hay integración con proveedores cloud: `cloud_escalado` es una etiqueta de ruta en el resultado, no una llamada a un proveedor. **Esta advertencia sobre endpoints remotos aplica al CLI:** si cambias `OLLAMA_BASE_URL` por un servidor remoto, el CLI enviará solicitudes a ese endpoint; verifica quién lo opera y sus condiciones antes de procesar datos. **Suite Enterprise tiene un límite distinto:** rechaza cualquier `OLLAMA_BASE_URL` que no use `localhost` literal o una IP loopback, así que no envía solicitudes a endpoints remotos.
- La detección de PII usa patrones regex para DNI/NIE, IBAN, tarjetas y teléfonos; no es una detección exhaustiva. Detectar PII no la anonimiza ni la elimina. En el CLI, el prompt de Ollama incluye canal, asunto y hasta los primeros 800 caracteres del cuerpo; remitente, `Reply-To` y cabeceras se usan localmente, pero no se incluyen. No envíes datos reales del CLI a un endpoint remoto basándote en esta detección. Enterprise limita Ollama a loopback y aplica sus propios guardrails; tampoco anonimiza el contenido.
- El coste del informe es una estimación calculada con constantes de precios, tokens medios y coste local amortizado definidos en `01_harness/eval_harness.py`; no es una cotización ni una medición de facturación real.
- `01_harness/golden_set.jsonl` contiene casos usados como entradas de inferencia y para calcular métricas de evaluación. No se usa para entrenar el modelo ni como ejemplos few-shot del prompt.
- Las métricas describen la ejecución evaluada y no garantizan resultados de producción.
- Los PDFs de referencia en español e inglés están disponibles aquí: [PDF en español](03_documentacion/Local%20Gatekeeper%20%E2%80%94%20Routing%20de%20IA%20en%20entornos%20regulados_ES.pdf) y [PDF en inglés](03_documentacion/Local%20Gatekeeper%20%E2%80%94%20AI%20Routing%20in%20Regulated%20Environments_EN.pdf).

### Persistencia y retención del CLI

El modo `--live` no guarda una copia íntegra del correo, pero sí crea una huella SHA-256 derivada del asunto, cuerpo, cabeceras y `Reply-To`, y almacena el resultado de clasificación en `gatekeeper_cache.db`. El resultado puede incluir un resumen generado que reproduzca información del correo. `results.jsonl` también contiene los resultados exportados y se sobrescribe en cada ejecución. La caché no tiene caducidad ni existe todavía un flujo de borrado o retención desde la aplicación; protege estos archivos y sus copias de seguridad como datos potencialmente sensibles y define un proceso de eliminación en el host.

El contenido del mensaje se procesa en memoria durante la ejecución. En el camino de inferencia del **CLI**, el asunto y hasta 800 caracteres del cuerpo se envían al endpoint configurado en `OLLAMA_BASE_URL`; con la configuración predeterminada ese endpoint es local. La etiqueta `cloud_escalado` no envía datos a la nube. Ni el detector regex ni el flujo actual anonimizan correos.

El código del kit indica licencia MIT en [license.md](license.md).
La idea inicial del clasificador v0.1 se inspiró en la publicación *AI model Routing* de Adi Agrawal. El documento fuente no se incluye en el repositorio.

## Suite Enterprise (fase local)

La aplicación Django está aislada bajo `enterprise/`; no reemplaza el CLI, el clasificador, el Golden Set existente ni sus scripts. Esta es una fase inicial de configuración y simulación local (incluyendo consulta opcional a Ollama en `/simulacion/`), no una suite operativa completa. Usa SQLite local (`enterprise/local.sqlite3`) por defecto y no configura buzones ni integra proveedores cloud ni despacho.

El [contrato del proyecto](03_documentacion/contract.md) fija los límites de producto, privacidad y calidad. El [roadmap de Enterprise](03_documentacion/roadmap.md) describe las fases propuestas y sus criterios de salida; no representa capacidades ya implementadas.

### Evolución prevista del flujo Enterprise

La dirección de producto aprobada es evolucionar hacia un flujo de **evaluación, expediente, clasificación, revisión humana y entrega trazable**. Esto describe el alcance objetivo; no significa que la Suite Enterprise ya ingiera buzones, conserve correos originales, gestione casos HITL ni envíe mensajes.

El expediente interno, identificado por un `case_id` estable, será la fuente de verdad para vincular el mensaje o su referencia, las decisiones de clasificación, las versiones de respuesta, las aprobaciones y los intentos de entrega. Una cola recibirá una entrega vinculada al expediente (por ejemplo, un `.eml` con manifiesto JSON o un enlace seguro, según se decida); el reenvío no será el mecanismo de seguimiento. Los reintentos deberán ser idempotentes y los resultados ambiguos requerirán reconciliación antes de repetir un envío.

Las respuestas asistidas serán borradores versionados que una persona podrá revisar y aprobar antes del envío. Para mensajes reales, cualquier generación con modelo tendrá que ejecutarse localmente; no se enviará el contenido a inferencia cloud. Editar el borrador o el destinatario invalidará su aprobación previa. Al cerrar un caso, toggles independientes podrán ofrecer propuestas para el Golden Set o para nuevas reglas; ninguna propuesta se añadirá ni activará automáticamente. La automatización de respuestas queda fuera de esta etapa.

Antes de conectar buzones reales se debe decidir si el original se conserva en un almacén protegido o se referencia desde el buzón, además de permisos de lectura, cifrado, retención, borrado y recuperación. El contenido original, las respuestas y los resúmenes pueden contener datos personales: no deben copiarse a auditoría, logs ni Golden Set sin revisión y minimización. Ningún correo real se enviará a inferencia cloud.

Con las dependencias del proyecto instaladas, desde la raíz:

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver 127.0.0.1:8000
```

Abre `http://127.0.0.1:8000/` (en Windows, si `venv/` está en la raíz del proyecto y `StatReloader` retrasa el arranque, usa `venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000 --noreload`). La aplicación requiere iniciar sesión; no hay registro público ni configuración multi-tenant. En modo local genera una clave aleatoria solo para el proceso si no se define `DJANGO_SECRET_KEY`, por lo que las sesiones se invalidan al reiniciar y las huellas HMAC de configuración no se pueden comparar entre ejecuciones. Para conservar trazabilidad entre reinicios, guarda la clave fuera del repositorio e inyéctala al proceso como variable de entorno. La aplicación no lee `DJANGO_SECRET_KEY` desde la bóveda de credenciales. En un despliegue, define `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY` mediante el gestor seguro del entorno y `DJANGO_ALLOWED_HOSTS`; configura HTTPS antes de exponerlo. La configuración de producción falla al arrancar si no se proporciona una lista explícita de hosts. No guardes secretos en el repositorio ni en `.env.example`. `DJANGO_DB_PATH` permite indicar otra ruta SQLite.

Las migraciones crean departamentos, colas y una regla de ejemplo. Todas las páginas de configuración, simulación, carga del Golden Set y auditoría requieren iniciar sesión, pero todavía no hay roles diferenciados: cualquier usuario autenticado puede acceder a ellas. La bóveda exige además el permiso `enterprise.manage_secret_vault` (incluido para superusuarios). No hay una pantalla de alta o gestión de usuarios; no crees cuentas para personas no autorizadas ni expongas esta fase como servicio compartido.

Departamentos, colas/destinos y reglas son configurables desde la UI. La simulación (`/simulacion/`) ejecuta el flujo local **Gatekeeper** (`evaluate_gatekeeper`) para solicitudes de canal `email` o `llamada` (transcripción de texto; todavía no hay ingesta de audio ni STT):

1. Detecta de forma determinista PII (`dni_nie`, `iban`, `tarjeta`, `telefono_es`), señales técnicas de seguridad (`SPF`/`DMARC` simulados, discrepancia `From` vs `Reply-To`, enlaces a IP directa) y menciones o negaciones explícitas de corte de servicio.
2. Si no hay riesgo de seguridad ni corte, evalúa las reglas activas en orden de prioridad ascendente (el número menor se evalúa primero) comparando frases literales sin distinguir mayúsculas (`Asunto`, `Contenido`, `Remitente` o `Asunto + contenido`; este último busca exclusivamente en el asunto y el cuerpo, nunca en el remitente ni en las cabeceras; en `contiene`, varias frases separadas por comas actúan como OR). Si coincide una regla, resuelve como `regla_local` sin llamar a ningún modelo.
3. Si ninguna regla coincide y está marcada la opción **Consultar SLM local (Ollama)**, invoca `OllamaLocalClassifier` (`OLLAMA_BASE_URL` acepta solo `localhost` literal o IP loopback, con HTTP(S), sin credenciales; se desactivan proxies de entorno y redirecciones). Envía únicamente canal, asunto y los primeros 800 caracteres del cuerpo, nunca remitente ni `Reply-To`.
4. Aplica guardrails finales: ante corte de servicio o riesgo alto siempre, y ante riesgo medio cuando la política así lo configura, JSON incompleto/inválido o indisponibilidad de Ollama, falla de forma segura derivando a `revision_humana`; si la confianza queda por debajo del umbral (`65` por defecto) sin PII ni riesgo, etiqueta `cloud_necesario` pero detiene la solicitud en el límite local para revisión humana sin transmitir datos fuera. Con `require_human_on_pii` activada, la PII detectada fuerza revisión humana antes de invocar el SLM; desactivada, Ollama loopback puede clasificar el asunto y hasta 800 caracteres originales del cuerpo, incluida PII. En ambos casos PII bloquea cualquier salida a cloud (`cloud_blocked`).

La simulación distingue explícitamente la ruta propuesta de la acción ejecutada (`simulacion`) y no guarda el contenido del mensaje ni envía correos. El SLM recibe solo canal, asunto y cuerpo (hasta 800 caracteres); remitente y `Reply-To` no forman parte de su entrada. Usa datos sintéticos o expresamente autorizados: la política desactivada no constituye autorización para datos reales. Texto y valores de PII no se guardan en auditoría, logs ni informes de la aplicación. Loopback no controla los logs, volcados, retención o seguridad del proceso Ollama ni del host: verifica su configuración antes de tratar datos reales. Las reglas persistidas con los alcances existentes siguen siendo válidas. La carga Golden Set se limita durante la recepción y valida JSONL UTF-8 (máximo 2 MiB y 500 casos) con `id` y el objeto `expected` (`cola_destino`, `urgencia`, `corte_servicio`, `contiene_pii`, `riesgo_seguridad`); `expected.route` admite las cuatro rutas del Gatekeeper y ya está adjudicado para los 12 casos del Golden Set incluido. En otros conjuntos sigue siendo opcional. Los casos opcionales `canal`, `from`, `reply_to`, `subject`, `body` y `headers` se validan cuando están presentes. El fichero no se persiste ni se envía a modelos o servicios cloud. La primera etapa de evaluación por lotes se ejecuta solo desde el comando local siguiente; no hay evaluación por lotes en la UI. Consulta la [adjudicación y matriz de rutas](03_documentacion/route_labels_review.md).

### Evaluación local del Golden Set

La Fase 2 está en progreso por etapas. Este primer incremento evalúa el Golden Set contra el snapshot actual de colas, reglas y política; Ollama loopback es opcional. Usa únicamente conjuntos sintéticos o expresamente autorizados. El comando no lee buzones ni correos reales por sí mismo, no llama a proveedores cloud y no sincroniza solicitudes web.

```bash
python manage.py evaluate_golden_set --input 01_harness/golden_set.jsonl
# Inferencia Ollama local opcional:
python manage.py evaluate_golden_set --input 01_harness/golden_set.jsonl --use-slm
# Elegir una ruta explícita fuera del repositorio:
python manage.py evaluate_golden_set --input 01_harness/golden_set.jsonl --output "C:\Users\me\Documents\golden-evaluation.json"
```

El informe JSON versionado se guarda por defecto bajo el directorio de estado local del usuario (fuera del repositorio); admite como máximo 2 MiB y 500 casos. Rechaza datasets inválidos antes de crear el informe, no sobrescribe archivos y rechaza rutas de red, incluidas unidades mapeadas, y rutas dentro del repositorio. Incluye IDs secuenciales seudónimos, huellas HMAC-SHA-256 del dataset y la configuración, huella SHA-256 del código, distribución y escalados por motivo permitido, métricas por clase y latencia observada alrededor de `evaluate_gatekeeper` (media, mediana y p95 por rango nearest-rank). La matriz de ruta y sus métricas usan solo casos con `expected.route`. Clases sin soporte y métricas sin denominador se marcan explícitamente como no disponibles. Tokens y costes quedan como no disponibles; no se inventan umbrales de negocio, costes ni uso de tokens. No incluye textos, remitentes, resúmenes ni IDs originales.

Las huellas identifican el dataset, el código y la configuración sin copiar las reglas, cuyos patrones podrían contener información sensible; se calculan con la clave `DJANGO_SECRET_KEY`, que debe mantenerse estable para comparar ejecuciones. Para repetir una evaluación hay que conservar el mismo dataset y volver a aplicar la configuración cuya huella HMAC coincida. Al usar Ollama se guarda el nombre configurado, pero esta primera versión no obtiene un digest inmutable del artefacto del modelo, por lo que el nombre no garantiza por sí solo una réplica exacta.

Este comando es un harness separado de la UI y del CLI/harness existente (`01_harness/` y `02_clasificador/`). El comparador cloud permanece pendiente: solo podrá habilitarse como opt-in para datos sintéticos o conjuntos autorizados después de aprobar proveedor y tratamiento; no se enviarán correos reales a inferencia cloud.

El ledger registra un identificador interno del operador (no su nombre/correo), fecha, acción, tipo e identificador del objeto, huellas HMAC de configuración y metadatos no sensibles de la simulación (`channel`, `route_outcome`, `contains_pii`, `security_risk`, `service_outage`, `human_review_required`, `cloud_blocked`), sin guardar textos ni resúmenes. Usa una `DJANGO_SECRET_KEY` estable y guardada fuera del repo para poder comparar huellas entre reinicios; rotarla cambia la referencia de huella. La aplicación bloquea actualizaciones y borrados del ledger; esto no protege frente a quien pueda editar directamente el fichero SQLite. Los destinos de correo son configuración almacenada localmente, no una integración: despachar una cola a un destino requiere una fase posterior explícita. Hasta entonces no hay lectura de cuentas Gmail/IMAP desde Enterprise, inferencia cloud, evaluación por lotes en UI ni envío de correo.

### Bóveda de credenciales

La sección **Bóveda** permite a un operador con el permiso `enterprise.manage_secret_vault` guardar, rotar, consultar el estado y eliminar credenciales con CSRF; los superusuarios reciben ese permiso por defecto. En la configuración local indicada arriba, el valor viaja por loopback HTTP al proceso web; el despliegue debe usar HTTPS. Desde el proceso se guarda en el almacén nativo del sistema mediante `keyring` (Windows Credential Manager, macOS Keychain o Secret Service en Linux). SQLite, el ledger y la interfaz solo reciben metadatos y una huella HMAC de servicio/alias; el valor nunca se vuelve a renderizar. Usa alias técnicos como `production` o `primary`, nunca nombres ni correos: el alias se utiliza como identificador visible en el almacén nativo. Si el backend nativo seguro no está disponible, la operación falla cerrada: no se usa un backend de texto plano ni un fichero alternativo. Los servicios incluyen Groq, OpenRouter, Ollama Cloud, Gmail OAuth, Microsoft 365 OAuth, OpenAI, Anthropic, Azure OpenAI, Gemini y credenciales empresariales genéricas.

Guardar una API key **no activa** el proveedor ni autoriza a enviarle datos. La inferencia cloud, Gmail y el despacho siguen sin conectarse en esta fase. Todos los POST y variables locales de la bóveda se marcan como sensibles para redactarlos también en informes de error de desarrollo; una prueba fuerza una excepción para verificar que el valor no aparece en HTML ni en los logs Django. La protección depende también de que el equipo y la cuenta del sistema operativo estén protegidos, el almacén esté desbloqueado solo para usuarios autorizados y los backups/rotación del vault se gestionen en el host. No se puede prometer ausencia absoluta de fugas en un host comprometido; el secreto existe brevemente en memoria y en el cuerpo POST durante la operación. En despliegues, usa HTTPS, restringe el acceso al servidor y configura el proxy para no registrar cuerpos POST. HSTS include-subdomains y preload quedan desactivados por defecto: actívalos con `DJANGO_HSTS_INCLUDE_SUBDOMAINS=1` o `DJANGO_HSTS_PRELOAD=1` solo tras verificar el dominio y todos sus subdominios. `DJANGO_SECRET_KEY` debe gestionarse aparte en el almacén seguro de despliegue o en el gestor de secretos del SO.

Comprobaciones de la suite:

```bash
python manage.py check
python manage.py test enterprise
```

`runserver` es solo para desarrollo local y escucha en loopback con el comando anterior. Aunque `DJANGO_DEBUG=0` activa redirección HTTPS, cookies seguras y HSTS (un año por defecto), este repositorio aún no documenta ni valida una configuración de producción con servidor WSGI, proxy TLS, estáticos, copias de seguridad y recuperación. En particular, no configura cabeceras de proxy de confianza; no expongas la aplicación detrás de un terminador TLS sin diseñar y probar esa configuración. El código actual no aporta aislamiento multiusuario por organización ni roles de negocio.

La auditoría es append-only a nivel de la aplicación, no un ledger inmutable frente a acceso directo al host o edición de SQLite. Las copias de seguridad de la base y del almacén de credenciales del sistema requieren controles y retención propios. No se promete riesgo cero ante un equipo comprometido: el secreto de bóveda existe brevemente en memoria y en el cuerpo POST mientras se procesa.
