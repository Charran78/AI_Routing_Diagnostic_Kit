# AI Routing Diagnostic Kit

Kit local de diagnóstico para clasificar solicitudes y evaluar un conjunto de casos de ejemplo. La clasificación de lenguaje se ejecuta con Ollama, configurado por defecto en el equipo local; el proyecto no integra proveedores cloud.

## Contenido

```text
01_harness/
  eval_harness.py
  golden_set.jsonl
  test_eval_harness.py
02_clasificador/
  email_classifier.py
  test_email_classifier.py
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

El clasificador escribe `02_clasificador/results.jsonl` y mantiene la caché en `02_clasificador/gatekeeper_cache.db`. Ambos son archivos locales generados al ejecutar el programa.

## Requisitos y configuración

- Python 3.10+ y las dependencias declaradas en `requirements.txt` (`requests` y `python-dotenv`).
- Ollama instalado y en ejecución para los casos que necesiten inferencia del modelo.
- El modelo configurado por defecto en `.env.example` es `qwen2.5:1.5b`. Descárgalo con `ollama pull qwen2.5:1.5b`.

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
```

El clasificador admite `--golden`, `--live` y `--no-cache`. `--golden` procesa `01_harness/golden_set.jsonl`; `--live` intenta leer el buzón IMAP configurado en `02_clasificador/.env`; `--no-cache` omite la lectura de resultados previos, pero las clasificaciones nuevas se siguen escribiendo en la caché SQLite. El harness requiere `02_clasificador/results.jsonl` y rechaza resultados con IDs ausentes, duplicados o ajenos al Golden Set.

Pruebas unitarias y de regresión:

```bash
python -m unittest discover -s 01_harness -p "test_*.py"
python -m unittest discover -s 02_clasificador -p "test_*.py"
```

## Alcance y límites

- No hay integración con proveedores cloud: `cloud_escalado` es una etiqueta de ruta en el resultado, no una llamada a un proveedor. Por defecto Ollama usa `http://localhost:11434`; si se cambia `OLLAMA_BASE_URL`, las solicitudes se envían al endpoint configurado.
- La detección de PII usa patrones regex para DNI/NIE, IBAN, tarjetas y teléfonos. Detectar PII no la anonimiza ni la elimina del texto; el texto original se entrega al endpoint de Ollama cuando se necesita inferencia.
- El coste del informe es una estimación calculada con constantes de precios, tokens medios y coste local amortizado definidos en `01_harness/eval_harness.py`; no es una cotización ni una medición de facturación real.
- `01_harness/golden_set.jsonl` contiene casos usados como entradas de inferencia y para calcular métricas de evaluación. No se usa para entrenar el modelo ni como ejemplos few-shot del prompt.
- Las métricas describen la ejecución evaluada y no garantizan resultados de producción.
- Los PDFs de referencia en español e inglés están disponibles aquí: [PDF en español](03_documentacion/Local%20Gatekeeper%20%E2%80%94%20Routing%20de%20IA%20en%20entornos%20regulados_ES.pdf) y [PDF en inglés](03_documentacion/Local%20Gatekeeper%20%E2%80%94%20AI%20Routing%20in%20Regulated%20Environments_EN.pdf).


El código del kit indica licencia MIT en [license.md](license.md).
