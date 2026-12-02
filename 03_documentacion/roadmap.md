# Roadmap de la Suite Enterprise

**Estado:** Fase 2 en progreso por etapas para `feature/enterprise-suite`
**Última revisión:** 2026-12-01
**Principio de planificación:** fases ordenadas por dependencias y criterios de salida; no se asignan fechas hasta conocer capacidad, alcance y riesgos.

Este roadmap se refiere a la suite oficial de clasificación y routing local/cloud. Soporte 360 (instalaciones, activos e incidencias) queda fuera y continúa exclusivamente en `360_control`. Los límites de privacidad, calidad y ramas están definidos en [`contract.md`](contract.md).

## Objetivo

Demostrar con datos cuándo un modelo local resuelve una solicitud con fiabilidad, cuándo una evaluación indica que se necesitaría capacidad cloud y cuándo corresponde revisión humana. La suite debe cuantificar calidad, escalados, latencia, tokens, coste y ahorro, y presentar sus límites con honestidad.

**Restricción de datos:** ningún correo real se envía a un proveedor de inferencia cloud. El fallback cloud se puede evaluar con datos sintéticos o conjuntos expresamente permitidos que no contengan correos reales. Si el sistema concluye que un correo real necesita cloud, no lo transmite: lo detiene localmente y lo deriva a revisión humana.

## Estado de partida

Ya están disponibles en la rama Enterprise:

- Aplicación Django local para configurar departamentos, colas y reglas, simular decisiones y consultar auditoría.
- Reglas con coincidencia literal, alternativas separadas por comas y alcance combinado de asunto y contenido.
- Motor Gatekeeper unificado en [`enterprise/domain.py`](../enterprise/domain.py) (`evaluate_gatekeeper`) y simulador unitario (`/simulacion/`) con soporte de canal `email` y `llamada` (transcripción), detección determinista de PII/seguridad, guardrails de corte/negación, integración opcional con SLM local vía Ollama ([`OllamaLocalClassifier`](../enterprise/adapters.py)) y fallo seguro a revisión humana.
- Carga validada y limitada del Golden Set en la aplicación (validación estructural sin persistencia ni evaluación por lotes aún).
- Bóveda basada en el almacén seguro nativo del sistema operativo.
- SQLite local por defecto y pruebas de dominio, adaptador y web de la aplicación.

Todavía no están conectados en la suite Enterprise: evaluación por lotes desde la UI, inferencia/benchmark cloud, lectura de buzones, transcripción de audio real (STT), despacho de correo, programación de envíos, operación HITL de extremo a extremo, métricas ROI de producción ni un despliegue productivo validado. El CLI y su harness siguen separados; sus métricas existentes no deben presentarse como funciones integradas de Enterprise.

Dirección aprobada para evolución posterior: combinar evaluación, expedientes con seguimiento por `case_id`, clasificación, revisión humana y entrega a colas. Las respuestas asistidas serán borradores auditables aprobados por una persona; al cerrar un caso podrán ofrecerse propuestas opt-in para el Golden Set o reglas. Esta dirección es planificación, no una capacidad disponible.

## Fases

### 0. Preservar la base y los límites — completada

- Mantener `main` como referencia del CLI original.
- Mantener la suite oficial en `feature/enterprise-suite`.
- Mantener Soporte 360 fuera de la suite oficial, en `360_control`.
- Conservar una base Django local con reglas, simulación, auditoría y bóveda.

**Salida:** las ramas y sus responsabilidades son identificables; la suite oficial no depende de los modelos de instalaciones, activos o incidencias.

### 1. Política de decisión y escalado humano — completada

Definir el contrato de datos de una decisión, sus razones y las tres salidas evaluables: local, cloud necesario y revisión humana. Implementar primero una política local, comprobable y explicable, sin invocar proveedores cloud ni conectar buzones.

Avance implementado y probado:

- Contrato de entrada/salida (`RoutingRequest`, `GatekeeperDecision`) en [`enterprise/domain.py`](../enterprise/domain.py) con salidas `regla_local`, `slm_local`, `cloud_necesario` (detenido en local) y `revision_humana`, motivos explícitos (`reasons`) y distinción entre decisión propuesta y `action_executed="simulacion"`.
- Bloqueo determinista de salida externa por PII, señales de seguridad (`SPF`/`DMARC`, `Reply-To`, enlaces IP), cortes de servicio (con protección ante negaciones explícitas) y fallo seguro ante indisponibilidad o JSON inválido del SLM local.
- Simulación unitaria en `/simulacion/` para canal `email` y `llamada` (transcripción), verificada con pruebas de dominio, adaptador y web (`test_gatekeeper.py`, `test_web.py`).
- Umbral de confianza y políticas de escalado configurables desde la UI, con validación en servidor y registro en auditoría.
- Inferencia Ollama opcional limitada a loopback; se deshabilitan proxies de entorno y redirecciones, y las respuestas incompletas o inválidas escalan a revisión humana.

**Criterio de salida:** pruebas de dominio y web demuestran que casos permitidos se enrutan localmente, casos inciertos pasan a humano y ninguna decisión de cloud envía contenido de correo real.

La salida de Fase 1 queda cubierta por los tests de reglas/SLM local, confianza baja, errores del clasificador y simulación/auditoría de política. No incluye evaluación por lotes, inferencia cloud, buzones ni despacho; esas capacidades siguen en fases posteriores.

### 2. Harness de evaluación comparable — en progreso

La primera etapa es un comando Django local que evalúa el Golden Set contra el snapshot de colas, reglas y política vigentes; no cambia el esquema de base de datos y no añade una UI. Acepta `expected.route` opcional en conjuntos externos; los 12 casos del Golden Set del proyecto ya tienen etiquetas adjudicadas y el comando genera matrices de confusión de rutas para ellos. Genera informes JSON versionados con IDs seudónimos y métricas locales, y puede consultar Ollama únicamente en loopback mediante `--use-slm`. Limita la entrada a 2 MiB y 500 casos, rechaza slugs de cola ambiguos y falla sin generar un informe si la validación no pasa. La latencia se mide alrededor de `evaluate_gatekeeper`; los motivos de escalado se agregan mediante códigos permitidos. El uso de tokens y los costes se declaran no disponibles, sin estimaciones ni umbrales de negocio inventados. La primera matriz de rutas obtuvo 10/12 (83,3 %) en una muestra de 12; es diagnóstica, no una validación de producción. Los dos desacuerdos se deben a riesgo medio sobreestimado por el SLM, que activó revisión humana.

El CLI/harness existente permanece separado. La evaluación comparativa con cloud sigue pendiente y solo podrá habilitarse como opt-in después de aprobar proveedor y tratamiento, exclusivamente con datos sintéticos o conjuntos expresamente autorizados que no contengan correos reales. No se leerán buzones ni se enviarán correos reales a inferencia cloud.

Medir, como mínimo:

- Precisión, especificidad y matriz de confusión por clase y por ruta.
- Tasa de escalado a cloud y a revisión humana, con sus motivos.
- Latencia y tokens, separando mediciones observadas de estimaciones.
- Calidad de datos, tamaño de muestra, modelo y configuración de cada ejecución.

**Criterio de salida de esta etapa local:** ejecuciones comparables con HMAC-SHA-256 del dataset y la configuración, huella SHA-256 del código, resultados sin contenido ni IDs fuente, métricas de ruta limitadas a casos con etiqueta esperada y latencia con método declarado. La clave `DJANGO_SECRET_KEY` debe mantenerse estable para comparar huellas entre ejecuciones. No se persisten las reglas individuales porque sus patrones podrían contener datos sensibles; repetir una ejecución requiere conservar por separado el mismo dataset y volver a aplicar la configuración identificada por su HMAC. Para Ollama se registra el nombre configurado, pero el adaptador aún no obtiene un digest inmutable del modelo. Las métricas no disponibles y clases sin soporte se distinguen de cero.

**Pendiente para completar Fase 2:** comparar con un baseline cloud opt-in bajo las restricciones de autorización anteriores y decidir cómo medir tokens/costes observados o estimados sin confundirlos. La Fase 2 no está completa; faltan el comparador cloud y su aprobación de proveedor/tratamiento.

### 3. ROI y evidencia operativa

Convertir los resultados del harness en una vista que permita comparar escenarios y periodos de día, semana, mes, trimestre y año.

Incluir:

- Coste observado cuando haya telemetría verificable y coste estimado cuando se usen tarifas o supuestos.
- Coste local y coste cloud desglosados; supuestos editables y trazables.
- Ahorro bruto y neto con fórmula, periodo, volumen y tasa de revisión humana visibles.
- Comparación entre política local, política híbrida simulada y política de referencia.
- Exportación de resultados agregados sin incluir contenido ni identificadores personales de correos.

**Criterio de salida:** una persona puede reproducir el cálculo desde los datos de entrada y distinguir claramente resultados medidos de proyecciones.

### 4. Configuración e integración operativa controlada

Implementar por etapas un flujo operativo cuyo expediente interno sea la fuente de verdad. El `case_id` correlacionará la recepción, las clasificaciones, las decisiones humanas, los borradores y las entregas; el buzón de destino no será el mecanismo de tracking.

Orden de trabajo:

1. **Contrato de datos y privacidad.** Decidir si el original se conserva como copia protegida o como referencia al buzón; definir permisos de lectura, cifrado, retención, borrado, límites de tamaño, backups y recuperación. No conectar correo real hasta aprobar este diseño y completar la evaluación con datos sintéticos o autorizados de la Fase 2.
2. **Expedientes y estados.** Crear el caso y su ciclo de vida; empezar con entradas sintéticas o un buzón de pruebas. Vincular la clasificación y sus metadatos al `case_id` sin copiar el cuerpo en auditoría o logs. El modelo de datos del expediente debe ser distinto del ledger append-only, que no es almacenamiento del mensaje.
3. **Revisión humana y respuesta asistida.** Presentar la clasificación y sus motivos al operador; permitir corregir la ruta y editar borradores versionados. La aprobación queda ligada a una versión y destinatario concretos, y se invalida ante cualquier edición. La generación asistida de respuestas para mensajes reales debe ser local; el proveedor y los límites de acceso al borrador se decidirán antes de implementarla. Esta etapa no envía respuestas automáticamente.
4. **Entrega controlada a cola.** Tras aprobación explícita, entregar el `.eml` con manifiesto JSON mínimo o un enlace seguro al expediente; seleccionar la forma durante el diseño del conector. Registrar destino, autorización, intentos y resultado con idempotencia. Ante resultado ambiguo, reconciliar antes de reintentar.
5. **Propuestas de aprendizaje al cierre.** Añadir toggles independientes, desactivados por defecto, para sugerir un caso del Golden Set o una regla. El operador podrá aceptar, editar o descartar cada propuesta. Los ejemplos se revisan y minimizan para eliminar datos personales; no se modifica automáticamente el Golden Set ni se activa una regla.

La ingesta, almacenamiento del original, entrega de correo e inferencia cloud son límites distintos y requieren permisos y controles independientes. La restricción de no enviar correos reales a inferencia cloud se mantiene.

Antes de activar conectores:

- Documentar los datos que se leen, almacenan, muestran y transmiten a cada destino.
- Separar la entrega a un destino empresarial explícitamente configurado de la inferencia cloud.
- Separar los roles y permisos para consultar el original, revisar o aprobar una respuesta y administrar reglas o datos de evaluación.
- Probar permisos mínimos, límites de acceso, CSRF/OAuth, errores, duplicados y efectos secundarios.
- Implementar idempotencia, auditoría de acción, confirmaciones y cancelación de trabajos programados.
- Definir retención y borrado por clase de dato, límites de tamaño, reintentos acotados y comportamiento ante indisponibilidad o resultado de entrega ambiguo.
- Mantener un interruptor operativo que detenga la ingestión o el despacho sin eliminar evidencia de auditoría.

**Criterio de salida:** las pruebas de integración reconstruyen el ciclo por `case_id`, comprueban permisos y retención, y demuestran que no hay envíos sin aprobación ni duplicados. La UI muestra el estado del expediente, la versión aprobada y el resultado de entrega; un envío de resultado incierto queda pendiente de reconciliación, no se reintenta a ciegas. La inferencia cloud continúa excluyendo correos reales.

### 5. Preparación para despliegue empresarial

Antes de presentar la suite como lista para producción, resolver y probar los requisitos operativos que hoy no cubre la fase local:

- Modelo de identidad, roles y separación de datos por organización si se ofrece multi-tenancy.
- Motor de base de datos y estrategia de migración, copias de seguridad y recuperación.
- Despliegue WSGI, TLS/proxy, archivos estáticos, configuración segura y gestión de secretos.
- Retención y eliminación automatizables para cada clase de datos.
- Registro, métricas de salud, alertas sin contenido sensible y procedimientos de incidentes.
- Pruebas de carga y de recuperación acordes al volumen objetivo.

**Criterio de salida:** guía reproducible de despliegue y recuperación, revisión de seguridad y privacidad, pruebas en un entorno equivalente al objetivo y riesgos residuales documentados. `runserver` no cuenta como despliegue productivo.

## Fuera de alcance de la suite oficial

- Instalaciones de clientes, inventario de activos, expedientes de incidencias e historial de sustituciones: pertenecen a Soporte 360 en `360_control`.
- Afirmar que un modelo local siempre es más seguro, preciso o barato sin mediciones.
- Enviar correos reales a proveedores de inferencia cloud o tratar una detección de PII como anonimización garantizada.
- Presentar simulaciones, costes estimados o resultados del CLI separado como funciones operativas de Enterprise.
- Activar conexiones, despacho o trabajos programados solo por guardar credenciales o asignar un destino.

## Revisión del roadmap

Se revisa al cerrar una fase, al cambiar una restricción de privacidad o al aparecer evidencia que altere prioridades. Un cambio de alcance debe actualizar este documento y [`contract.md`](contract.md) antes de implementar la nueva política. Las fechas y compromisos de entrega se añaden solo tras estimar dependencias, capacidad y criterios de aceptación.
