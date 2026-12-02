# Arquitectura del Clasificador Gatekeeper Local (v0.1)

**Sistema objetivo:** Windows 10/11, macOS o Linux

**Hardware mínimo:** CPU moderna (4 núcleos), 8–12 GB RAM (GPU opcional)

**Modelos compatibles:** Cualquier modelo servido por Ollama (`qwen2.5:0.5b` o `qwen2.5:1.5b` recomendados)

**Licencia:** MIT

---

## 1. Objetivo

El clasificador local actúa como **Gatekeeper** antes de asignar un ticket a una cola humana (`facturacion`, `soporte_tecnico`, `atencion_general`, `escalado_humano_inmediato`) o antes de enviar contexto a un modelo cloud externo:

1. **Caché SQLite:** evita reprocesar solicitudes idénticas.
2. **Pre-filtro determinista:** resuelve peticiones inequívocas mediante reglas rápidas sin invocar al modelo.
3. **Detector determinista de PII y señales técnicas:** localiza DNI/NIE, IBAN, tarjetas, teléfonos y analiza cabeceras `SPF`, `DKIM`, `DMARC` y discrepancias `From` vs `Reply-To`.
4. **Inferencia estructurada con SLM local (Ollama):** exige salida JSON estricta (`format` schema) con temperatura `0.0`.
5. **Política de gobernanza (Post-Guardrails):** PII y señales de riesgo bloquean la salida cloud. En Enterprise, `require_human_on_pii` determina si la PII detectada exige revisión humana antes del SLM; si está desactivada, Ollama loopback recibe el asunto y hasta 800 caracteres del cuerpo original, sin remitente ni `Reply-To`.

---

## 2. Diagrama de flujo

```text
┌──────────────────────────────┐
│ Entrada (Email / Llamada)    │
│ - golden_set.jsonl (--golden)│
│ - Buzon IMAP (--live)        │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Caché SQLite (SHA-256)       │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Detector PII + Cabeceras     │
│ (DNI, IBAN, SPF/DKIM/DMARC)  │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Pre-filtro de Reglas         │
│ (ej. copia factura simple)   │
└──────────────┬───────────────┘
               ▼ (si no aplica regla)
┌──────────────────────────────┐
│ SLM Local (Ollama)           │
│ - JSON Schema estricto       │
│ - temperature = 0.0          │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Guardrails de Gobernanza     │
│ - Corte servicio -> Humano   │
│ - PII / Phishing -> No Cloud │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Salida: Consola + results    │
└──────────────────────────────┘
```

---

## 3. Esquema de salida JSON

```json
{
  "cola_destino": "soporte_tecnico | facturacion | atencion_general | escalado_humano_inmediato",
  "urgencia": "baja | media | alta | critica",
  "corte_servicio": "boolean",
  "contiene_pii": "boolean",
  "riesgo_seguridad": "ninguno | bajo | medio | alto",
  "confianza": "integer 0-100",
  "resumen_corto": "string"
}
```

---

## 4. Dirección arquitectónica prevista para Enterprise

Esta sección describe una evolución aprobada, **aún no implementada**. No cambia la arquitectura del CLI v0.1 documentada arriba. El estado actual de Enterprise es simulación local; el contrato y las fases de implementación están en [`contract.md`](contract.md) y [`roadmap.md`](roadmap.md).

El expediente interno será la fuente de verdad del flujo y usará un `case_id` estable. La cola será un destino de entrega, no el sistema de seguimiento. El expediente vinculará el mensaje original o una referencia autorizada, la decisión de routing, las revisiones humanas, las respuestas propuestas y los intentos de entrega.

```mermaid
flowchart TD
    A[Fuente autorizada] --> B[Crear expediente case_id]
    B --> C[Resolver almacenamiento o referencia del original]
    C --> D[Clasificar localmente y registrar decisión]
    D --> E[Revisión humana y corrección de ruta]
    E --> F[Crear o editar borrador versionado]
    F --> G{¿Persona aprueba esta versión y destinatario?}
    G -->|No| F
    G -->|Sí| H[Entrega controlada a la cola]
    H --> I{¿Resultado confirmado?}
    I -->|Sí| J[Registrar entrega y cerrar o continuar caso]
    I -->|No o ambiguo| K[Reconciliar o pedir intervención; no reintentar a ciegas]
    J --> L{¿Sugerencias al cerrar habilitadas?}
    L -->|No| M[Caso cerrado]
    L -->|Sí| N[Proponer caso Golden Set y/o regla]
    N --> O{¿Operador acepta cada propuesta?}
    O -->|No| M
    O -->|Sí| P[Validar y registrar aceptación explícita]
    P --> M
    style D fill:#bbdefb,color:#0d47a1
    style E fill:#fff3e0,color:#e65100
    style G fill:#fff3e0,color:#e65100
    style H fill:#f3e5f5,color:#7b1fa2
    style N fill:#c8e6c9,color:#1a5e20
```

### Invariantes del flujo previsto

- La recepción, almacenamiento del original, inferencia y entrega son capacidades independientes, con permisos, auditoría y controles propios. En Enterprise, PII puede procesarse temporalmente en Ollama loopback cuando `require_human_on_pii` está desactivada; al activarla, la revisión humana ocurre antes del SLM. La salida cloud sigue prohibida ante PII en ambos casos.
- La autorización para procesar datos reales no se presume. El texto original no se persiste en auditoría, logs ni informes, y remitente y `Reply-To` no se envían al SLM.
- Antes de ingestar correo real se decidirán el modo de conservar o referenciar el original, los permisos de lectura, cifrado, retención, borrado, límites de tamaño y recuperación. El cuerpo del mensaje no se incorpora al ledger de auditoría.
- Una aprobación corresponde a una versión concreta del borrador y a un destinatario; cualquier cambio exige una nueva aprobación.
- Los borradores podrán prepararse por una persona o con asistencia local. La tecnología de redacción y sus controles aún deben diseñarse; procesar mensajes reales con un generador cloud no está permitido.
- Las entregas tendrán identidad idempotente por caso, versión aprobada y destino. Si el resultado es ambiguo, se reconciliará antes de repetir el efecto externo.
- Las propuestas para Golden Set y reglas usarán toggles independientes, estarán desactivadas por defecto y requerirán aceptación humana. Los ejemplos de evaluación se revisarán y minimizarán; el original no se copia automáticamente.
- La generación de respuestas automáticas queda fuera de esta etapa. Puede reconsiderarse después de medir calidad y definir límites de intención, aprobación y parada operativa.
