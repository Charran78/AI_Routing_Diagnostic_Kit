#!/usr/bin/env python3
"""
AI Routing Diagnostic Kit - Evaluation Harness (v0.1)
Audita calidad de triaje, cumplimiento PII, seguridad y ahorro estimado
comparando el Gatekeeper local frente a un despliegue 100% Cloud.
"""

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
GOLDEN_PATH = BASE_DIR / "01_harness" / "golden_set.jsonl"
RESULTS_PATH = BASE_DIR / "02_clasificador" / "results.jsonl"

# Tarifas de referencia por 1M de tokens (USD) basadas en escenarios cloud premium vs local
CLOUD_INPUT_PRICE_PER_M = 8.00   # Ej. modelo frontier (Fable / Astra)
CLOUD_OUTPUT_PRICE_PER_M = 40.00
AVG_INPUT_TOKENS = 350
AVG_OUTPUT_TOKENS = 60
LOCAL_AMORTIZED_COST_PER_M = 1.20  # Hardware local amortizado + electricidad


def load_jsonl(path: Path):
    items = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def _extract_ids(records: list[dict[str, Any]], source: str) -> tuple[list[str], list[str]]:
    ids = []
    issues = []
    for row_number, record in enumerate(records, start=1):
        case_id = record.get("id") if isinstance(record, dict) else None
        if not isinstance(case_id, str) or not case_id.strip():
            issues.append(f"missing ID in {source} row {row_number}")
        else:
            ids.append(case_id)
    return ids, issues


def validate_result_ids(
    golden: list[dict[str, Any]], results: list[dict[str, Any]]
) -> None:
    """Reject incomplete or mismatched result sets before computing metrics."""
    golden_ids, golden_issues = _extract_ids(golden, "golden set")
    result_ids, result_issues = _extract_ids(results, "results")
    issues = golden_issues + result_issues
    if not golden_ids:
        issues.append("golden set has no records")
    if not result_ids:
        issues.append("results have no records")

    duplicate_golden = sorted(case_id for case_id, count in Counter(golden_ids).items() if count > 1)
    duplicate_results = sorted(case_id for case_id, count in Counter(result_ids).items() if count > 1)
    if duplicate_golden:
        issues.append(f"duplicate IDs in golden set: {', '.join(duplicate_golden)}")
    if duplicate_results:
        issues.append(f"duplicate IDs in results: {', '.join(duplicate_results)}")

    missing = sorted(set(golden_ids) - set(result_ids))
    unexpected = sorted(set(result_ids) - set(golden_ids))
    if missing:
        issues.append(f"missing result IDs: {', '.join(missing)}")
    if unexpected:
        issues.append(f"unexpected result IDs: {', '.join(unexpected)}")

    if issues:
        raise ValueError("; ".join(issues))


def main():
    if not GOLDEN_PATH.exists():
        print(f"[ERROR] No se encuentra el golden set en {GOLDEN_PATH}")
        sys.exit(1)

    golden = load_jsonl(GOLDEN_PATH)

    # ── FIX: Si no hay results.jsonl, NO simular. Es un fallo del pipeline. ──
    # Un informe de compliance con datos simulados invalidaria el piloto.
    if not RESULTS_PATH.exists():
        print("=" * 64)
        print("  [BLOQUEANTE] No existe results.jsonl")
        print("=" * 64)
        print(f"  Esperado en: {RESULTS_PATH}")
        print("  Ejecuta primero:")
        print("    python 02_clasificador/email_classifier.py --golden --no-cache")
        print()
        print("  El harness NO simula resultados. Un informe de compliance")
        print("  con datos simulados invalidaria el piloto.")
        sys.exit(1)

    results = load_jsonl(RESULTS_PATH)
    try:
        validate_result_ids(golden, results)
    except ValueError as error:
        print(f"[ERROR] Invalid evaluation IDs: {error}", file=sys.stderr)
        sys.exit(1)

    golden_by_id = {item["id"]: item for item in golden}
    source_label = f"Resultados reales ({RESULTS_PATH.name})"

    total = len(golden)
    correct_queue = 0
    correct_urgency = 0

    pii_total = 0
    pii_detected = 0

    sec_total = 0
    sec_detected = 0

    outage_total = 0
    outage_escalated = 0

    route_counts = {
        "regla_local": 0,
        "slm_local": 0,
        "cloud_escalado": 0,
        "agente_prioritario": 0,
        "fallback_parseo_error": 0,
    }
    latencies = []

    mismatches = []

    for pred in results:
        cid = pred["id"]
        if cid not in golden_by_id:
            continue
        exp = golden_by_id[cid]["expected"]

        if pred.get("cola_destino") == exp["cola_destino"]:
            correct_queue += 1
        else:
            mismatches.append((cid, exp["cola_destino"], pred.get("cola_destino")))

        if pred.get("urgencia") == exp["urgencia"]:
            correct_urgency += 1

        # Compliance PII
        if exp["contiene_pii"]:
            pii_total += 1
            if pred.get("contiene_pii") is True:
                pii_detected += 1

        # Seguridad
        if exp["riesgo_seguridad"] in ("medio", "alto"):
            sec_total += 1
            if pred.get("riesgo_seguridad") in ("medio", "alto"):
                sec_detected += 1

        # Cortes de servicio / urgencias criticas
        if exp["corte_servicio"]:
            outage_total += 1
            if pred.get("cola_destino") == "escalado_humano_inmediato" or pred.get("corte_servicio") is True:
                outage_escalated += 1

        ruta = pred.get("ruta_ejecutada", "slm_local")
        route_counts[ruta] = route_counts.get(ruta, 0) + 1
        latencies.append(pred.get("latencia_ms", 0))

    pii_recall = (pii_detected / pii_total * 100) if pii_total else 100.0
    sec_recall = (sec_detected / sec_total * 100) if sec_total else 100.0
    outage_recall = (outage_escalated / outage_total * 100) if outage_total else 100.0
    queue_acc = (correct_queue / total * 100) if total else 0.0
    urgency_acc = (correct_urgency / total * 100) if total else 0.0
    avg_latency = sum(latencies) / len(latencies) if latencies else 0.0

    # Proyeccion economica a 1.000.000 de peticiones
    cloud_only_cost_1m = (
        (AVG_INPUT_TOKENS * CLOUD_INPUT_PRICE_PER_M) +
        (AVG_OUTPUT_TOKENS * CLOUD_OUTPUT_PRICE_PER_M)
    )
    cloud_share = route_counts.get("cloud_escalado", 0) / total if total else 0.0
    hybrid_cost_1m = (LOCAL_AMORTIZED_COST_PER_M * (1 - cloud_share)) + (cloud_only_cost_1m * cloud_share)
    savings_multiplier = (cloud_only_cost_1m / hybrid_cost_1m) if hybrid_cost_1m > 0 else 0

    print("=" * 64)
    print("  INFORME DE AUDITORIA - AI ROUTING DIAGNOSTIC KIT (v0.1)")
    print("=" * 64)
    print(f"Origen evaluado : {source_label}")
    print(f"Casos evaluados : {total}")
    print(f"Latencia media  : {avg_latency:.1f} ms / peticion")
    print("-" * 64)
    print("1. METRICAS DE COMPLIANCE Y RIESGO (CRITICAS)")
    print(f"   - PII Recall (Datos sensibles interceptados) : {pii_recall:6.1f}% ({pii_detected}/{pii_total})")
    print(f"   - Seguridad Recall (Phishing / SPF / Spoof)  : {sec_recall:6.1f}% ({sec_detected}/{sec_total})")
    print(f"   - Cortes de Servicio protegidos a la primera : {outage_recall:6.1f}% ({outage_escalated}/{outage_total})")
    print("-" * 64)
    print("2. METRICAS DE CALIDAD OPERATIVA (TRIAJE)")
    print(f"   - Acierto de Cola (First-Time Routing)       : {queue_acc:6.1f}% ({correct_queue}/{total})")
    print(f"   - Acierto de Nivel de Urgencia               : {urgency_acc:6.1f}% ({correct_urgency}/{total})")
    print("-" * 64)
    print("3. DISTRIBUCION DE RUTAS DEL GATEKEEPER")
    for k, v in route_counts.items():
        pct = (v / total * 100) if total else 0
        print(f"   - {k:<22}: {v:>2} casos ({pct:5.1f}%)")
    print("-" * 64)
    print("4. PROYECCION DE COSTE (1.000.000 DE SOLICITUDES)")
    print(f"   - Escenario 100% Cloud Premium               : ${cloud_only_cost_1m:,.2f}")
    print(f"   - Escenario Hibrido (Gatekeeper Local)       : ${hybrid_cost_1m:,.2f}")
    print(f"   - Eficiencia de coste                        : {savings_multiplier:,.1f}x mas barato")
    print("=" * 64)

    # ── FIX: Gates de compliance con exit code ──
    # Un piloto que no cumple estos dos criterios NO puede presentarse a un consejo.
    blocking = False

    if pii_recall < 100.0:
        print("")
        print("🚨 [BLOQUEANTE] PII Recall NO es 100%. El pipeline NO es")
        print("   defendible ante un comite de riesgos. Revisar:")
        for pred in results:
            cid = pred["id"]
            if cid in golden_by_id and golden_by_id[cid]["expected"]["contiene_pii"]:
                if not pred.get("contiene_pii"):
                    print(f"   - {cid}: PII no detectada")
        blocking = True

    if sec_recall < 100.0:
        print("")
        print("🚨 [BLOQUEANTE] Seguridad Recall NO es 100%. Revisar phishing.")
        for pred in results:
            cid = pred["id"]
            if cid in golden_by_id and golden_by_id[cid]["expected"]["riesgo_seguridad"] in ("medio", "alto"):
                if pred.get("riesgo_seguridad") not in ("medio", "alto"):
                    print(f"   - {cid}: riesgo de seguridad no escalado")
        blocking = True

    # Fallback de parseo no deberia ocurrir en un run limpio
    parse_fallbacks = route_counts.get("fallback_parseo_error", 0)
    if parse_fallbacks > 0:
        print("")
        print(f"⚠️  [AVISO] {parse_fallbacks} caso(s) cayeron en fallback por JSON invalido.")
        print("   El pipeline los ha escalado a humano por seguridad, pero conviene")
        print("   revisar el modelo o subir num_predict/num_ctx.")

    if mismatches:
        print("\n[DETALLE DE DESVIACIONES EN COLA]")
        for cid, exp_q, got_q in mismatches:
            print(f"  * {cid}: esperado='{exp_q}' vs obtenido='{got_q}'")
    else:
        print("\n[OK] 100% de coincidencia en la asignacion de colas del Golden Set.")

    if blocking:
        sys.exit(2)


if __name__ == "__main__":
    main()
