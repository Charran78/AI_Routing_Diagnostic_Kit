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
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Dirección local de Ollama. |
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

- No hay integración con proveedores cloud: `cloud_escalado` es una etiqueta de ruta en el resultado, no una llamada a un proveedor. Por defecto Ollama usa `http://localhost:11434`; si cambias `OLLAMA_BASE_URL` por un servidor remoto, el clasificador enviará solicitudes a ese endpoint. Verifica quién lo opera y sus condiciones de tratamiento antes de procesar datos.
- La detección de PII usa patrones regex para DNI/NIE, IBAN, tarjetas y teléfonos; no es una detección exhaustiva. Detectar PII no la anonimiza ni la elimina. Cuando se necesita inferencia, el prompt de Ollama incluye el canal, el asunto y hasta los primeros 800 caracteres del cuerpo; el remitente, `Reply-To` y las cabeceras se usan localmente, pero no se incluyen en ese prompt. No envíes datos reales a un endpoint remoto basándote en esta detección.
- El coste del informe es una estimación calculada con constantes de precios, tokens medios y coste local amortizado definidos en `01_harness/eval_harness.py`; no es una cotización ni una medición de facturación real.
- `01_harness/golden_set.jsonl` contiene casos usados como entradas de inferencia y para calcular métricas de evaluación. No se usa para entrenar el modelo ni como ejemplos few-shot del prompt.
- Las métricas describen la ejecución evaluada y no garantizan resultados de producción.
- Los PDFs de referencia en español e inglés están disponibles aquí: [PDF en español](03_documentacion/Local%20Gatekeeper%20%E2%80%94%20Routing%20de%20IA%20en%20entornos%20regulados_ES.pdf) y [PDF en inglés](03_documentacion/Local%20Gatekeeper%20%E2%80%94%20AI%20Routing%20in%20Regulated%20Environments_EN.pdf).

### Persistencia y retención del CLI

El modo `--live` no guarda una copia íntegra del correo, pero sí crea una huella SHA-256 derivada del asunto, cuerpo, cabeceras y `Reply-To`, y almacena el resultado de clasificación en `gatekeeper_cache.db`. El resultado puede incluir un resumen generado que reproduzca información del correo. `results.jsonl` también contiene los resultados exportados y se sobrescribe en cada ejecución. La caché no tiene caducidad ni existe todavía un flujo de borrado o retención desde la aplicación; protege estos archivos y sus copias de seguridad como datos potencialmente sensibles y define un proceso de eliminación en el host.

El contenido del mensaje se procesa en memoria durante la ejecución. En el camino de inferencia, el asunto y hasta 800 caracteres del cuerpo se envían al endpoint configurado en `OLLAMA_BASE_URL`; con la configuración predeterminada ese endpoint es local. La etiqueta `cloud_escalado` no envía datos a la nube. Ni el detector regex ni el flujo actual anonimizan correos.

El código del kit indica licencia MIT en [license.md](license.md).
La idea inicial del clasificador v0.1 se inspiró en la publicación *AI model Routing* de Adi Agrawal. El documento fuente no se incluye en el repositorio.

## Suite Enterprise (fase local)

La aplicación Django está aislada bajo `enterprise/`; no reemplaza el CLI, el clasificador, el Golden Set existente ni sus scripts. Esta fase ofrece configuración y simulación de reglas, además de registro manual básico de soporte y activos; todavía no es una suite operativa completa. Usa SQLite local (`enterprise/local.sqlite3`) por defecto y no configura buzones ni integra proveedores.

Con las dependencias del proyecto instaladas, desde la raíz:

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver 127.0.0.1:8000
```

Abre `http://127.0.0.1:8000/`. La aplicación requiere iniciar sesión; no hay registro público ni configuración multi-tenant. En modo local genera una clave aleatoria solo para el proceso si no se define `DJANGO_SECRET_KEY`, por lo que las sesiones se invalidan al reiniciar y las huellas HMAC de configuración no se pueden comparar entre ejecuciones. Para conservar trazabilidad entre reinicios, guarda la clave fuera del repositorio e inyéctala al proceso como variable de entorno. La aplicación no lee `DJANGO_SECRET_KEY` desde la bóveda de credenciales. En un despliegue, define `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY` mediante el gestor seguro del entorno y `DJANGO_ALLOWED_HOSTS`; configura HTTPS antes de exponerlo. La configuración de producción falla al arrancar si no se proporciona una lista explícita de hosts. No guardes secretos en el repositorio ni en `.env.example`. `DJANGO_DB_PATH` permite indicar otra ruta SQLite.

Las migraciones crean departamentos, colas y una regla de ejemplo. Las páginas de configuración, simulación, carga del Golden Set y auditoría requieren iniciar sesión, pero todavía no tienen permisos diferenciados: cualquier usuario autenticado puede acceder a ellas. El módulo de expedientes y activos sí exige permisos explícitos: `enterprise.view_support_data` permite consultar; `enterprise.manage_support_data` permite consultar y gestionar. No se asignan automáticamente a usuarios ordinarios; asígnalos solo a operadores autorizados. La bóveda exige además `enterprise.manage_secret_vault` (incluido para superusuarios). No hay una pantalla de alta o gestión de usuarios; no crees cuentas para personas no autorizadas ni expongas esta fase como servicio compartido.

Departamentos, colas/destinos y reglas son configurables desde la UI. La simulación evalúa reglas en orden de prioridad ascendente (el número menor se evalúa primero) y compara frases literales sin distinguir mayúsculas. El alcance puede ser **Asunto**, **Contenido**, **Remitente** o **Asunto + contenido**; este último busca exclusivamente en el asunto y el cuerpo, nunca en el remitente ni en las cabeceras. En `contiene`, se pueden indicar varias frases separadas por comas: cualquiera de ellas basta para coincidir (OR). Se eliminan los espacios alrededor de cada frase, las entradas vacías se ignoran y una lista sin frases no coincide. Estas comparaciones se realizan en memoria, sin guardar el texto ni llamar a inferencia; las reglas persistidas con los alcances existentes siguen siendo válidas. La carga Golden Set se limita durante la recepción y valida JSONL UTF-8 (máximo 2 MiB y 500 casos) con `id` y el objeto `expected` (`cola_destino`, `urgencia`, `corte_servicio`, `contiene_pii`, `riesgo_seguridad`); los casos opcionales `canal`, `from`, `reply_to`, `subject`, `body` y `headers` se validan cuando están presentes. El fichero no se persiste ni se envía a modelos o servicios cloud.

El ledger registra un identificador interno del operador (no su nombre/correo), fecha, acción, tipo e identificador del objeto, además de huellas HMAC de configuración. Usa una `DJANGO_SECRET_KEY` estable y guardada fuera del repo para poder comparar huellas entre reinicios; rotarla cambia la referencia de huella. La aplicación bloquea actualizaciones y borrados del ledger; esto no protege frente a quien pueda editar directamente el fichero SQLite. Los destinos de correo son configuración almacenada localmente, no una integración: despachar una cola a un destino requiere una fase posterior explícita. Hasta entonces no hay lectura de cuentas Gmail, conexión de proveedores, inferencia ni envío de correo.

### Expedientes y activos (módulo local)

Operadores con los permisos indicados pueden registrar instalaciones de cliente, activos e incidencias desde **Instalaciones**, **Activos** e **Incidencias**. Una incidencia conserva el identificador de instalación y, opcionalmente, el activo; nombre y correo declarados por separado para quien informa y para la persona afectada; resumen operativo y descripción manual; hora del incidente declarada opcionalmente (interpretada según la zona horaria configurada en Django, `Europe/Madrid` por defecto); recepción del sistema; estado, prioridad y cola. No se asume que quien informa sea la persona afectada. La recepción y los eventos usan timestamps conscientes de zona horaria almacenados en UTC; la UI de cronologías muestra UTC.

Las historias de incidencias y activos son append-only desde la aplicación. El registro de un activo crea el primer evento de su historia. Abrir una incidencia asociada a un activo añade a su historia únicamente una referencia `INC-…`, no copia la descripción. Las intervenciones se registran en la historia del activo y, cuando se vinculan, en la de la incidencia. La sustitución crea el activo nuevo, registra la relación anterior/nueva/incidencia, actualiza el estado del anterior y añade eventos en las dos historias de activo dentro de una transacción; la cronología de la incidencia también identifica ambos activos. Los cambios de estado, prioridad y cola de una incidencia dejan nota en su cronología. Estos datos sirven para tramitar el caso, reconstruir actuaciones y apoyar la revisión humana del historial del activo; no se envían a inferencia ni se usan para entrenar modelos. Aún no se calculan recurrencia, coste de reparación, SLA ni recomendaciones de sustitución. La auditoría general guarda solo metadatos identificadores y no incluye texto del caso, correos ni credenciales. Se redactan patrones habituales de credenciales en los campos de descripción y notas y los POST de soporte se marcan como sensibles en informes de error; estas medidas no detectan todos los secretos ni sustituyen la revisión del operador.

Registra solo los datos personales y operativos necesarios. **No pegues cuerpos completos de correo, credenciales, claves, tokens ni adjuntos en descripciones o notas.** No hay ingestión de correo, carga de adjuntos, sincronización, servicios cloud, multi-tenant ni aislamiento de expedientes por operador. No se implementa todavía una política o herramienta de retención/borrado para estos expedientes: define y aplica la retención en el host y protege la base de datos y sus copias de seguridad como datos sensibles. El historial es append-only a nivel de aplicación, no frente a administradores del host o edición directa de SQLite.

Las migraciones `0005` y `0006` añaden las tablas de soporte y el evento de registro de activo después de `0004_alter_routingrule_match_field`, sin recrear la base existente. Para probar la cadena de migraciones usa una ruta SQLite temporal con `DJANGO_DB_PATH`; no borres ni recrees `enterprise/local.sqlite3`.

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
