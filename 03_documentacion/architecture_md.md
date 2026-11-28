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
5. **Política de gobernanza (Post-Guardrails):** si hay corte de servicio, riesgo de seguridad alto o PII sensible, fuerza el bloqueo de nube y el escalado prioritario.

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
