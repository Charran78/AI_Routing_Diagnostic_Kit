#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${SCRIPT_DIR}/02_clasificador/.env"

echo "============================================================"
echo "  AI Routing Diagnostic Kit (v0.1) - Demo Gatekeeper Local"
echo "============================================================"

if [ ! -f "${ENV_FILE}" ]; then
  if [ ! -f "${SCRIPT_DIR}/.env.example" ]; then
    echo "[ERROR] No se encuentra ${SCRIPT_DIR}/.env.example" >&2
    exit 1
  fi
  cp "${SCRIPT_DIR}/.env.example" "${ENV_FILE}"
  echo "[INFO] Creado 02_clasificador/.env desde .env.example"
fi

echo ""
echo "[1/2] Ejecutando clasificador Gatekeeper sobre golden_set.jsonl..."
python "${SCRIPT_DIR}/02_clasificador/email_classifier.py" --golden

echo ""
echo "[2/2] Ejecutando harness de auditoria (Calidad, PII, Seguridad y Coste)..."
python "${SCRIPT_DIR}/01_harness/eval_harness.py"

echo ""
echo "Demo completada. Resultados guardados en ${SCRIPT_DIR}/02_clasificador/results.jsonl"
