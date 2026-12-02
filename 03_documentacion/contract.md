# Contrato del proyecto

**Estado:** vigente para `feature/enterprise-suite`
**Última revisión:** 2026-12-02

Este documento fija los límites de producto y los criterios de ingeniería de la suite oficial. No sustituye al README ni describe funciones que aún no existen. Una capacidad se considera disponible solo cuando está implementada, probada y documentada.

## Propósito

La suite debe ayudar a una empresa a decidir, con resultados medibles, qué solicitudes puede resolver un modelo local, cuáles requerirían un proveedor cloud y cuáles deben pasar a una persona. Su valor debe demostrarse con calidad de clasificación, escalados, latencia, coste y ahorro comparables; no se presume que el modelo local siempre sea suficiente ni que cloud sea siempre mejor.

La interfaz debe permitir a una persona no técnica configurar la operación. La CLI y el harness existentes se mantienen como herramientas independientes mientras no se apruebe y pruebe expresamente una integración.

## Límites de producto

- La suite oficial vive en `feature/enterprise-suite`; `main` conserva el clasificador CLI y su harness.
- Instalaciones, activos e incidencias de Soporte 360 pertenecen exclusivamente a `360_control`. No son una dependencia de la suite oficial. Una futura oferta opcional no cambia este límite.
- La suite Enterprise configura y simula reglas. Cuando ninguna regla resuelve una solicitud, la simulación puede consultar opcionalmente Ollama local; no lee buzones, no despacha correo, no llama a proveedores cloud ni demuestra rendimiento de producción.
- En Enterprise, `OLLAMA_BASE_URL` solo admite `localhost` literal o una dirección IP loopback, sin credenciales. El transporte no sigue redirecciones ni hereda proxies del entorno. Un endpoint inválido, una respuesta malformada o JSON incompleto falla de forma segura a revisión humana.
- Las etiquetas de destino y las credenciales guardadas no activan por sí solas integraciones, inferencia ni envío. La consulta a Ollama se limita a la simulación y puede desactivarse allí; ninguna decisión implica despacho.
- Las salidas de producto que se deben evaluar son procesamiento local, cloud necesario y revisión humana. Una salida calculada no implica que se haya ejecutado la acción.

### Dirección aprobada, aún no implementada

La evolución prevista combina evaluación comparable, expediente interno y operación con revisión humana (HITL). Esta dirección no cambia las capacidades actuales: cualquier ingesta, persistencia de originales, gestión de casos o envío requiere implementación, pruebas y documentación propias.

- El expediente identificado por un `case_id` estable será la fuente de verdad del ciclo de vida. Vinculará el mensaje o una referencia autorizada al mensaje, decisiones y versiones de clasificación, borradores, aprobaciones y entregas. Una cola o buzón será un destino de entrega, no el sistema de seguimiento.
- La entrega podrá materializarse como `.eml` con manifiesto JSON o como enlace seguro al expediente. La forma se decidirá al diseñar el conector y el modelo de acceso. El manifiesto contendrá solo los metadatos necesarios y no reemplazará al original.
- Las respuestas asistidas serán borradores versionados. Una persona deberá aprobar la versión exacta antes de enviarla; cualquier cambio de contenido o destinatario invalidará esa aprobación. Si un modelo participa en la redacción de respuestas para mensajes reales, deberá ejecutarse localmente; no se enviará ese contenido a inferencia cloud. La automatización de respuestas no forma parte de esta etapa.
- Los intentos de entrega se asociarán al caso y a la versión aprobada, con idempotencia y estados explícitos. Un resultado de envío ambiguo no autoriza un reintento ciego: debe reconciliarse o pasar a intervención humana.
- Al cerrar el caso, opciones independientes y desactivables podrán proponer un ejemplo para el Golden Set o una regla nueva. Las propuestas requieren revisión y aceptación explícitas; nunca alteran automáticamente el conjunto ni la política activa.

## Privacidad y datos

- El contenido de correos reales no se envía a proveedores de inferencia cloud. Esta es una restricción del producto, no una opción que pueda habilitarse accidentalmente desde la UI.
- La inferencia Enterprise opcional se ejecuta únicamente contra Ollama en loopback. El prompt local contiene canal, asunto y hasta 800 caracteres del cuerpo; no incluye remitente ni `Reply-To`. El contenido se procesa en memoria y no se guarda en auditoría.
- La política `require_human_on_pii` define si la PII exige revisión humana antes de inferir: desactivada, Ollama loopback puede recibir el asunto y hasta 800 caracteres originales del cuerpo, incluida PII detectada, sin anonimización previa; activada, cualquier PII detectada fuerza `revision_humana` antes de invocar el SLM. En ambos casos la salida a cloud permanece bloqueada cuando hay PII, independientemente de confianza o ruta local.
- La autorización para procesar datos reales no se presume por esta capacidad ni por la política desactivada. Las evaluaciones y pruebas usan datos sintéticos o expresamente autorizados.
- Loopback limita el destino de red, pero no garantiza por sí mismo que Ollama, el sistema operativo o el host no registren, almacenen temporalmente o expongan el prompt mediante logs, volcados o controles locales. La operación con datos reales requiere proteger el host y verificar la configuración y retención del servicio Ollama.
- El asunto y el cuerpo enviados al SLM se limitan al proceso local en memoria: no se persisten en auditoría, logs ni informes de evaluación. Estos artefactos solo pueden contener metadatos permitidos y banderas/códigos de PII, nunca el valor detectado ni fragmentos de texto. Remitente y `Reply-To` no forman parte de `LocalClassifierInput`.
- Un resultado «cloud necesario» para un correo real no autoriza su envío: debe detenerse en el límite local y quedar pendiente de revisión humana. Cloud puede compararse con datos sintéticos o conjuntos de evaluación expresamente permitidos que no contengan correos reales.
- La detección de PII, el enmascaramiento por patrones y la redacción no demuestran anonimización ni autorizan una transferencia externa.
- La lectura de buzones y el despacho a destinos configurados son capacidades distintas de la inferencia cloud. No se habilitan hasta definir explícitamente permisos, datos transferidos, efectos secundarios, retención y controles operativos.
- Antes de conservar correos originales en expedientes se debe acordar si se guardará una copia protegida o una referencia al buzón, quién podrá leerla, y cómo se cifrará, retendrá, borrará, respaldará y recuperará. Esta decisión es una condición previa para ingesta de correo real; el documento no presupone que SQLite actual sea un almacén apropiado para cuerpos de correo.
- Los borradores, resúmenes, respuestas y propuestas de aprendizaje pueden contener datos personales. Su generación asistida para mensajes reales será local y su acceso se controlará como contenido del caso; se excluyen de auditoría, logs, telemetría y Golden Set por defecto. Cualquier extracción para evaluación requiere revisión, minimización y autorización del conjunto de datos.
- Se minimizan los datos persistidos. El texto del mensaje y los secretos no se incluyen en auditoría, logs, errores, métricas ni telemetría.
- Las credenciales se guardan en el almacén seguro nativo del sistema operativo. Si el almacén seguro no está disponible, se falla de forma cerrada; no se usa texto plano como alternativa.
- La retención y eliminación deben ser explícitas para cada clase de dato. No se promete riesgo cero ni inmutabilidad frente a quien controle el host o la base de datos.

## Arquitectura y comportamiento

- La política de routing debe ser explícita, inspeccionable y separada de la UI, los proveedores y los efectos de despacho.
- Las decisiones se toman de forma determinista cuando existan reglas o guardrails verificables. La incertidumbre, los conflictos, la baja confianza y los casos de impacto alto deben poder escalar a revisión humana.
- El ciclo futuro del expediente debe tener estados y transiciones explícitos desde recepción hasta cierre. El `case_id` debe conservar correlación entre clasificación, decisión humana, borradores, aprobación y entrega sin usar el asunto o el remitente como clave de seguimiento.
- La aprobación se vincula a una versión concreta de respuesta y destinatario. Cada modificación crea una versión nueva y exige nueva aprobación; todas las transiciones y decisiones humanas se auditan sin copiar el contenido sensible al ledger.
- El sistema falla de forma segura ante configuración inválida, proveedor no disponible, resultado malformado o error de permisos. No debe degradarse silenciosamente a una ruta que transmita datos.
- Todo efecto externo futuro requiere autorización explícita, límites operativos, trazabilidad e idempotencia. Los reintentos solo se aplican cuando el efecto y la clave de idempotencia están definidos; ante resultado ambiguo se requiere reconciliación antes de repetirlo.
- Las propuestas para Golden Set y reglas se mantienen separadas de las decisiones activas. Incorporar un ejemplo o activar una regla requiere revisión humana, validación y registro de aceptación.
- Las métricas distinguen valores observados de estimaciones. Ahorro, coste, calidad y latencia deben declarar sus datos de entrada, periodo y limitaciones.
- La configuración debe ser operable desde la UI y validada en el servidor; los valores críticos no se codifican como políticas ocultas.

## Seguridad y trazabilidad

- Se aplican mínimo privilegio, protección CSRF, validación en servidor y separación de permisos por función sensible.
- La auditoría registra metadatos mínimos suficientes para reconstruir acciones; nunca copia cuerpos de correo, credenciales ni contenido sensible.
- Los errores se gestionan de forma específica y se registran con contexto no sensible. No se silencian fallos ni se exponen secretos en mensajes al usuario.
- Las afirmaciones sobre privacidad, seguridad, ahorro o fiabilidad deben corresponder a controles y pruebas verificables. Una prueba de patrones no se presenta como garantía de anonimización.
- Las integraciones y el despliegue no se consideran listos para producción hasta documentar y probar autenticación, transporte, permisos, retención, observabilidad, copias de seguridad y recuperación aplicables.

## Calidad de ingeniería

- El código Python nuevo incluye anotaciones de tipos completas, sigue PEP 8 y mantiene responsabilidades cohesivas.
- La lógica de dominio se prueba sin infraestructura; los flujos con base de datos, permisos, bóveda o UI requieren pruebas de integración; los fallos corregidos requieren pruebas de regresión.
- Los cambios de esquema deben tener migraciones revisables y probarse sin borrar ni recrear bases de datos de usuario.
- La validación mínima de Enterprise incluye `python manage.py check`, `python manage.py makemigrations --check --dry-run` y `python manage.py test enterprise`. También se ejecutan las pruebas CLI/harness afectadas por el cambio.
- La documentación y los ejemplos se actualizan junto con el comportamiento. No se anuncian como terminadas funciones simuladas o todavía no conectadas.

## Definition of Done

Un cambio está terminado cuando:

1. Respeta el propósito, los límites de rama y las restricciones de privacidad de este contrato.
2. Incluye validación de entradas, manejo de errores y permisos adecuados a su impacto.
3. Añade o actualiza pruebas unitarias, de integración y de regresión según el comportamiento afectado.
4. Supera los checks aplicables y no deja migraciones pendientes.
5. Actualiza README, roadmap y documentación técnica cuando cambian capacidades, riesgos o configuración.
6. Declara claramente lo que no cubre y cualquier riesgo residual conocido.

## Cambios al contrato

Una propuesta que modifique los límites de datos, el uso de cloud, el alcance de Soporte 360, las integraciones o los requisitos de seguridad debe explicar el motivo, las alternativas, los riesgos y el plan de reversión. Este contrato se actualiza después de acordar la decisión y antes de implementar una excepción a sus invariantes.

### Decisión aprobada: PII en inferencia local

- **Motivo:** permitir clasificación local útil de entradas que contienen PII sin convertir la detección de PII en una anonimización implícita o en una transferencia cloud.
- **Alternativas consideradas:** exigir revisión humana para toda PII antes de cualquier modelo; o permitir SLM loopback bajo la política explícita, reservando la revisión previa para cuando `require_human_on_pii` esté activa. Se adopta la segunda: preserva el control configurable sin relajar el límite cloud.
- **Riesgos y controles:** Ollama local procesa temporalmente texto original y puede producir un resumen con contenido sensible; la inferencia se mantiene en loopback, remitente y `Reply-To` se excluyen, PII bloquea cloud y texto/PII no se persisten en auditoría, logs o informes de la aplicación. Loopback no controla los logs, volcados, retención ni seguridad del proceso Ollama o del host; la detección por patrones no es exhaustiva.
- **Reversión:** activar `require_human_on_pii` para forzar HITL previo al SLM. No requiere migración porque el campo existente tiene default `False`.
