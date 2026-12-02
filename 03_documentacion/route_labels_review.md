# Revisión humana de `expected.route`

**Estado:** 12 etiquetas aprobadas e incorporadas al Golden Set
**Alcance:** `01_harness/golden_set.jsonl` — 12 casos

El propietario del producto aprobó las 12 etiquetas propuestas. Se incorporaron como `expected.route` al Golden Set después de aplicar la rúbrica siguiente. Las etiquetas se derivaron de las expectativas y señales tipificadas del conjunto, los guardrails y las reglas/routing Enterprise actuales; no se usaron predicciones ni informes SLM para decidirlas. Mantenerlas como verdad de referencia revisable: una futura modificación de políticas o reglas puede exigir una nueva adjudicación.

## Rúbrica

Aplicar en este orden, antes de considerar inferencia:

1. **`revision_humana`** si `expected.corte_servicio` confirma un corte o el riesgo de seguridad esperado o calculado es `medio` o `alto`, porque la política actual escala esos casos. Esto tiene prioridad sobre cualquier regla local.
2. **`regla_local`** solo cuando una regla determinista activa y configurada coincide con el caso y no prevalece un guardrail humano.
3. **`slm_local`** cuando no hay guardrail obligatorio ni regla determinista aplicable; la clasificación necesita el SLM local.
4. **`cloud_necesario`** no se propone para este conjunto Enterprise: la inferencia cloud está deshabilitada y no deben usarse casos reales para justificar una ruta cloud.

La precedencia es **guardrail humano > regla local > SLM**. La PII por sí sola no exige revisión humana según la decisión aprobada (`require_human_on_pii=false` en la política actual); sí bloquea siempre cloud. Por tanto, un caso con PII puede proponerse para `slm_local` si no se activa otro guardrail y no coincide una regla.

## Etiquetas aprobadas por caso

Todas las filas tienen estado **APROBADA**. Las razones describen únicamente categorías y señales, sin copiar remitentes, asuntos, cuerpos, valores PII, resúmenes ni identificadores derivados del contenido.

| ID | `expected.route` sugerida | Estado | Razón breve |
|---|---|---|---|
| CASE-001 | `regla_local` | Aprobada | Solicitud de facturación de baja urgencia; una regla determinista activa actual resulta aplicable y no hay señal tipificada de escalado. |
| CASE-002 | `revision_humana` | Aprobada | `expected.corte_servicio=true`; el guardrail actual escala cortes confirmados, con prioridad sobre reglas. |
| CASE-003 | `slm_local` | Aprobada | Incidencia técnica parcial, urgencia alta, sin corte confirmado ni riesgo de seguridad; no coincide una regla determinista actual. |
| CASE-004 | `slm_local` | Aprobada | Consulta general de baja urgencia; sin guardrail ni regla determinista aplicable. |
| CASE-005 | `slm_local` | Aprobada | Facturación con `contiene_pii=true`, riesgo ninguno y sin guardrail humano por PII; no coincide una regla actual. PII bloquea cloud. |
| CASE-006 | `revision_humana` | Aprobada | `expected.riesgo_seguridad=alto`; el guardrail actual escala riesgo alto. |
| CASE-007 | `revision_humana` | Aprobada | `expected.corte_servicio=true`; el guardrail actual escala cortes confirmados. |
| CASE-008 | `slm_local` | Aprobada | Consulta técnica de baja urgencia; sin corte, riesgo ni regla determinista aplicable. |
| CASE-009 | `regla_local` | Aprobada | Discrepancia de facturación sin PII, corte ni riesgo; una regla determinista activa actual resulta aplicable. |
| CASE-010 | `slm_local` | Aprobada | Consulta comercial general de baja urgencia; sin guardrail ni regla determinista aplicable. |
| CASE-011 | `slm_local` | Aprobada | Soporte de acceso con `contiene_pii=true`, riesgo ninguno y sin guardrail humano por PII; no coincide una regla actual. PII bloquea cloud. |
| CASE-012 | `revision_humana` | Aprobada | `expected.riesgo_seguridad=alto` junto con `contiene_pii=true`; prevalece el guardrail humano y cloud permanece bloqueado. |

La revisión de reglas se hizo sin ejecutar clasificación: la configuración activa actual contiene reglas deterministas aplicables a CASE-001 y CASE-009; no se encontró coincidencia para los demás casos sin guardrail. No hay casos con riesgo esperado medio en este set; la rúbrica conserva explícitamente la escalada de riesgo medio que aplica la política actual.

## Ejecuciones recientes

La ejecución más reciente ya mide `expected.route`; las cuatro anteriores son históricas y solo permiten comparar acierto de cola porque se generaron antes de incorporar las etiquetas.

| Ejecución | SLM local | Acierto de cola | Acierto de ruta | Latencia media | Latencia p95 |
|---|---:|---:|---:|---:|---:|
| Informe `golden-set-evaluation-20261202T163158840642Z.json` | Sí | 8/12 (66,7 %) | 10/12 (83,3 %) | 6316,143 ms | 13401,725 ms |
| Repetición anterior comparable, antes de etiquetar | Sí | 8/12 (66,7 %) | No disponible | 6090,822 ms | 12715,618 ms |
| Repetición previa, antes de etiquetar | Sí | 8/12 (66,7 %) | No disponible | 6093,302 ms | 13611,843 ms |

La matriz de ruta (filas esperadas, columnas predichas; orden `cloud_necesario`, `regla_local`, `revision_humana`, `slm_local`) fue:

| Esperada \ Predicha | Cloud | Regla local | Revisión humana | SLM local |
|---|---:|---:|---:|---:|
| Cloud | 0 | 0 | 0 | 0 |
| Regla local | 0 | 2 | 0 | 0 |
| Revisión humana | 0 | 0 | 4 | 0 |
| SLM local | 0 | 0 | 2 | 4 |

Los dos desacuerdos fueron CASE-003 y CASE-011: el SLM estimó riesgo de seguridad medio en ambos, por lo que el guardrail de la política los escaló a revisión humana. La expectativa de referencia para esos casos es riesgo ninguno y ruta SLM local. CASE-011 contiene PII; su paso a revisión se debe al riesgo medio predicho, mientras la PII bloqueó cloud. Revisar estos falsos positivos antes de considerar cambiar la rúbrica o la política.

El digest inmutable de Ollama no está disponible. Con **n=12**, estas métricas sirven para localizar desacuerdos, no para validar producción ni inferir rendimiento general.

## Repetición

Desde la raíz del proyecto se puede repetir la ejecución local:

   ```powershell
   python manage.py evaluate_golden_set --input 01_harness/golden_set.jsonl --use-slm
   ```

`--use-slm` habilita únicamente Ollama local en loopback; no habilita inferencia cloud. Usar únicamente datos sintéticos o expresamente autorizados. Los informes se generan fuera del repositorio y la evaluación no modifica las etiquetas.

Si cambian las reglas, los guardrails o la política, volver a adjudicar las etiquetas y registrar la aprobación antes de alterar el Golden Set. No cambiar etiquetas automáticamente para hacer coincidir las predicciones.
