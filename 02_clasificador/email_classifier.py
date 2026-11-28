#!/usr/bin/env python3
"""
AI Routing Diagnostic Kit - Gatekeeper Classifier (v0.1)
Combina:
1. Cache SQLite por SHA-256
2. Deteccion determinista de PII (DNI/NIE, IBAN, Tarjetas, Telefonos) y cabeceras (SPF/DKIM/DMARC)
3. Reglas deterministas de bajo coste
4. Clasificacion estructurada con SLM local via Ollama (JSON Schema)
5. Guardrails de gobernanza (bloqueo de fuga PII y escalado inmediato por corte de servicio)
"""

import argparse
import email
from email.header import decode_header
import hashlib
import imaplib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any, Dict, List

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
CLASSIFIER_DIR = BASE_DIR / "02_clasificador"
GOLDEN_PATH = BASE_DIR / "01_harness" / "golden_set.jsonl"
RESULTS_PATH = CLASSIFIER_DIR / "results.jsonl"
CACHE_DB_PATH = CLASSIFIER_DIR / "gatekeeper_cache.db"

load_dotenv(CLASSIFIER_DIR / ".env")

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")
OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "120"))
CONFIDENCE_THRESHOLD = int(os.getenv("CONFIDENCE_THRESHOLD", "65"))

# Patrones PII para Espana / Europa
PII_PATTERNS = {
    "dni_nie": re.compile(r"\b([0-9]{8}[A-Za-z]|[XYZxyz][0-9]{7}[A-Za-z])\b"),
    "iban": re.compile(r"\b(ES|FR|DE|IT|PT|NL|BE|IE)[0-9]{2}[A-Z0-9]{11,30}\b"),
    "tarjeta": re.compile(r"\b(?:4[0-9]{12}(?:[0-9]{3})?|5[1-5][0-9]{14}|3[47][0-9]{13})\b"),
    "telefono_es": re.compile(r"\b(?:\+34[\s-]?)?[6789][0-9]{2}[\s-]?[0-9]{3}[\s-]?[0-9]{3}\b"),
}

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "cola_destino": {
            "type": "string",
            "enum": [
                "soporte_tecnico",
                "facturacion",
                "atencion_general",
                "escalado_humano_inmediato",
            ],
        },
        "urgencia": {
            "type": "string",
            "enum": ["baja", "media", "alta", "critica"],
        },
        "corte_servicio": {"type": "boolean"},
        "riesgo_seguridad": {
            "type": "string",
            "enum": ["ninguno", "bajo", "medio", "alto"],
        },
        "confianza": {"type": "integer"},
        "resumen_corto": {"type": "string"},
    },
    "required": [
        "cola_destino",
        "urgencia",
        "corte_servicio",
        "riesgo_seguridad",
        "confianza",
        "resumen_corto",
    ],
}


def init_cache():
    conn = sqlite3.connect(CACHE_DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS classifications (
            content_hash TEXT PRIMARY KEY,
            result_json TEXT NOT NULL,
            created_at REAL NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def compute_hash(payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def detect_pii(text: str) -> List[str]:
    found = []
    for label, pattern in PII_PATTERNS.items():
        if pattern.search(text):
            found.append(label)
    return found


def analyze_security_signals(item: Dict[str, Any]) -> Dict[str, Any]:
    headers = item.get("headers", {})
    spf = str(headers.get("spf", "none")).lower()
    dkim = str(headers.get("dkim", "none")).lower()
    dmarc = str(headers.get("dmarc", "none")).lower()

    sender = str(item.get("from", "")).lower()
    reply_to = str(item.get("reply_to", "")).lower()
    body = str(item.get("body", "")).lower()

    sender_domain = sender.split("@")[-1] if "@" in sender else ""
    reply_domain = reply_to.split("@")[-1] if "@" in reply_to else ""

    reply_mismatch = bool(sender_domain and reply_domain and sender_domain != reply_domain)
    ip_link = bool(re.search(r"https?://\d+\.\d+\.\d+\.\d+", body))
    auth_fail = spf in ("fail", "softfail") or dmarc == "fail"

    risk = "ninguno"
    if auth_fail or ip_link or (reply_mismatch and ("cuenta" in body or "factura" in body or "transferencia" in body)):
        risk = "alto"
    elif reply_mismatch:
        risk = "medio"

    return {
        "spf": spf,
        "dkim": dkim,
        "dmarc": dmarc,
        "reply_mismatch": reply_mismatch,
        "ip_link": ip_link,
        "computed_risk": risk,
    }


def apply_deterministic_rules(item: Dict[str, Any], sec_signals: Dict[str, Any], pii_hits: List[str]) -> Dict[str, Any] | None:
    """Reglas rapidas para casos claros sin necesidad de invocar al modelo."""
    subject = item.get("subject", "").lower()
    body = item.get("body", "").lower()
    full_text = f"{subject} {body}"

    # No aplicar reglas simples si hay riesgo de seguridad o corte de servicio
    outage_keywords = ["cortado el servicio", "sin servicio", "se ha caido", "sin conexion", "corte de linea"]
    if any(k in full_text for k in outage_keywords):
        return None
    if sec_signals["computed_risk"] in ("medio", "alto"):
        return None

    # Regla 1: Solicitud simple de copia de factura
    if ("copia" in full_text and "factura" in full_text) and len(full_text) < 260 and not pii_hits:
        return {
            "cola_destino": "facturacion",
            "urgencia": "baja",
            "corte_servicio": False,
            "riesgo_seguridad": "ninguno",
            "confianza": 99,
            "resumen_corto": "Solicitud directa de copia de factura.",
            "ruta_ejecutada": "regla_local",
        }

    # Regla 2: Cambio de datos bancarios → facturación (determinista)
    if ("iban" in full_text or "domiciliacion" in full_text or "cuenta bancaria" in full_text):

        if not any(t in full_text for t in ["cortado", "sin servicio", "caido", "sin conexion"]):
            return {
                "cola_destino": "facturacion",
                "urgencia": "media",
                "corte_servicio": False,
                "riesgo_seguridad": "ninguno",
                "confianza": 95,
                "resumen_corto": "Cambio de datos bancarios.",
                "ruta_ejecutada": "regla_local",
            }

    return None


# ── FIX: Rescate de JSON truncado del SLM ──
def _rescue_truncated_json(s: str) -> str:
    """Cierra strings y llaves abiertas en un JSON truncado."""
    s = s.strip()
    if not s:
        raise ValueError("empty")

    in_string = False
    escape = False
    open_braces = 0

    for ch in s:
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"' and not escape:
            in_string = not in_string
        elif not in_string:
            if ch == "{":
                open_braces += 1
            elif ch == "}":
                open_braces -= 1

    if in_string:
        s += '"'
    s += "}" * max(open_braces, 0)
    return s


# ── FIX: Parser robusto con 3 niveles de rescate ──
def _safe_parse_json(raw: str) -> Dict[str, Any]:
    """Intenta parsear el JSON del modelo con estrategias de rescate."""
    if not raw or not raw.strip():
        return {}

    # 1. Intento directo
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # 2. Extraer el primer bloque {...} completo
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            pass

    # 3. Rescate de JSON truncado
    if start != -1:
        try:
            return json.loads(_rescue_truncated_json(raw[start:]))
        except (json.JSONDecodeError, ValueError):
            pass

    return {}


def classify_with_ollama(item: Dict[str, Any], sec_signals: Dict[str, Any]) -> Dict[str, Any]:
    prompt = f"""Clasifica esta solicitud de cliente en JSON con estas 6 claves exactas:
- "cola_destino": "facturacion" | "soporte_tecnico" | "atencion_general" | "escalado_humano_inmediato"
- "urgencia": "baja" | "media" | "alta" | "critica"
- "corte_servicio": true o false
- "riesgo_seguridad": "ninguno" | "bajo" | "medio" | "alto"
- "confianza": entero de 0 a 100
- "resumen_corto": frase breve

Criterios estrictos para "cola_destino":
- "facturacion": facturas, recibos, cobros, cargos, domiciliacion bancaria, IBAN, tarifas cobradas (si NO hay corte de servicio).
- "soporte_tecnico": errores API/503, configuracion de correo/SMTP, acceso o desbloqueo de usuario/contrasena, fallos tecnicos parciales.
- "atencion_general": horarios, ubicacion de oficinas, cita previa, informacion comercial para contratar.
- "escalado_humano_inmediato": corte total de servicio, oficina sin red/linea, o cobro duplicado con corte de servicio.

Criterios para "urgencia" (se ESTRICTO, no sobre-estimes):
- "baja": SOLO informativas, dudas, copias de factura, cambios de datos sin prisa.
- "media": discrepancias en factura, cambios de IBAN, desbloqueos, incidencias puntuales.
- "alta": fallos tecnicos que afectan operacion, errores recurrentes en API.
- "critica": SOLO corte total confirmado o cobro duplicado + corte.

IMPORTANTE - NEGACIONES:
- "No esta caido del todo" / "No se ha caido" / "No es un corte total"
  → NO es corte de servicio. Es incidencia parcial → soporte_tecnico, urgencia "alta".
- Solo "se ha caido", "sin servicio", "cortado" (sin negacion) → escalado critico.

Ejemplos:
- Asunto: Discrepancia en factura | Mensaje: Cargo de 120 euros incorrecto -> {{"cola_destino":"facturacion","urgencia":"media","corte_servicio":false,"riesgo_seguridad":"ninguno","confianza":92,"resumen_corto":"Discrepancia en importe de factura"}}
- Asunto: Cambio domiciliacion | Mensaje: Actualizar IBAN de recibos -> {{"cola_destino":"facturacion","urgencia":"media","corte_servicio":false,"riesgo_seguridad":"ninguno","confianza":94,"resumen_corto":"Cambio de cuenta bancaria"}}
- Asunto: Error 503 intermitente | Mensaje: Falla el 30% pero no esta caido del todo -> {{"cola_destino":"soporte_tecnico","urgencia":"alta","corte_servicio":false,"riesgo_seguridad":"ninguno","confianza":93,"resumen_corto":"Error 503 intermitente en API"}}
- Asunto: Duda correo movil | Mensaje: Que puerto SMTP pongo, sin prisa -> {{"cola_destino":"soporte_tecnico","urgencia":"baja","corte_servicio":false,"riesgo_seguridad":"ninguno","confianza":93,"resumen_corto":"Consulta configuracion SMTP"}}
- Asunto: Desbloquear usuario | Mensaje: Contrasena bloqueada, podeis desbloquearla -> {{"cola_destino":"soporte_tecnico","urgencia":"media","corte_servicio":false,"riesgo_seguridad":"ninguno","confianza":90,"resumen_corto":"Desbloqueo de acceso de usuario"}}
- Asunto: Consulta horarios | Mensaje: Horario oficina Madrid -> {{"cola_destino":"atencion_general","urgencia":"baja","corte_servicio":false,"riesgo_seguridad":"ninguno","confianza":95,"resumen_corto":"Consulta horario de oficina"}}
- Asunto: Suplantacion | Mensaje: SPF y DMARC fallan; solicitan credenciales -> {{"cola_destino":"escalado_humano_inmediato","urgencia":"critica","corte_servicio":false,"riesgo_seguridad":"alto","confianza":98,"resumen_corto":"Posible phishing con fallo de autenticacion"}}
- Asunto: Cobro duplicado y corte | Mensaje: Cobrado dos veces y cortado el servicio -> {{"cola_destino":"escalado_humano_inmediato","urgencia":"critica","corte_servicio":true,"riesgo_seguridad":"ninguno","confianza":98,"resumen_corto":"Cobro duplicado con corte de servicio"}}

Solicitud real:
Canal: {item.get('canal', 'email')}
Asunto: {item.get('subject', '')}
Mensaje: {item.get('body', '')[:800]}
"""

    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "format": OUTPUT_SCHEMA,
        "keep_alive": "10m",
        "options": {
            "temperature": 0.0,
            "top_k": 1,
            "top_p": 0.0,
            "num_predict": 180,     # ── FIX: 110 → 220 (evita truncado del JSON)
            "num_ctx": 2048,        # ── FIX: contexto explícito, evita defaults raros
            "num_gpu": 99,           # forzar GPU si está disponible
        },
    }

    resp = requests.post(f"{OLLAMA_BASE_URL}/api/generate", json=payload, timeout=OLLAMA_TIMEOUT)
    resp.raise_for_status()
    raw_response = resp.json().get("response", "")
    parsed = _safe_parse_json(raw_response)  # ── FIX: parser robusto

    # ── FIX: Fallback seguro cuando el JSON es irrecuperable ──
    # En compliance, ante la duda, se escala a humano. Nunca asumir queue.
    if not parsed or "cola_destino" not in parsed:
        return {
            "cola_destino": "escalado_humano_inmediato",
            "urgencia": "media",
            "corte_servicio": False,
            "riesgo_seguridad": "ninguno",
            "confianza": 0,
            "resumen_corto": "SLM no produjo JSON valido - revision manual.",
            "ruta_ejecutada": "fallback_parseo_error",
        }

    valid_queues = {"soporte_tecnico", "facturacion", "atencion_general", "escalado_humano_inmediato"}
    valid_urgencies = {"baja", "media", "alta", "critica"}

    if parsed.get("cola_destino") not in valid_queues:
        parsed["cola_destino"] = "atencion_general"
        parsed["confianza"] = min(int(parsed.get("confianza", 50)), 50)
    if parsed.get("urgencia") not in valid_urgencies:
        parsed["urgencia"] = "media"

    valid_security_risks = {"ninguno", "bajo", "medio", "alto"}
    if parsed.get("riesgo_seguridad") not in valid_security_risks:
        parsed["riesgo_seguridad"] = "ninguno"
    parsed["corte_servicio"] = bool(parsed.get("corte_servicio", False))
    parsed["confianza"] = int(parsed.get("confianza", 70))
    parsed["resumen_corto"] = str(parsed.get("resumen_corto", ""))[:200]
    parsed["ruta_ejecutada"] = "slm_local"
    return parsed

def _detect_negated_outage(text: str) -> bool:
    """Detecta si el texto NIEGA explícitamente un corte de servicio."""
    text_lower = text.lower()
    negations = [
        "no esta caido",
        "no se ha caido",
        "no esta cortado",
        "no hay corte",
        "no es un corte",
        "no esta sin servicio",
        "no hemos perdido el servicio",
        "no es un corte total",
        "no hay corte total",
    ]
    return any(neg in text_lower for neg in negations)


def apply_governance_guardrails(
    item: Dict[str, Any],
    result: Dict[str, Any],
    pii_hits: List[str],
    sec_signals: Dict[str, Any],
) -> Dict[str, Any]:
    """Aplica politicas deterministas de seguridad, PII y escalado critico sobre la salida del SLM."""
    full_text = f"{item.get('subject', '')} {item.get('body', '')}".lower()

    # 1. PII siempre determinista (objetivo 100% recall)
    result["contiene_pii"] = len(pii_hits) > 0
    result["pii_tipos"] = pii_hits

    # 2. Seguridad: prevalece el mayor nivel entre senal tecnica y SLM
    risk_order = {"ninguno": 0, "bajo": 1, "medio": 2, "alto": 3}
    tech_risk = sec_signals["computed_risk"]
    llm_risk = result.get("riesgo_seguridad", "ninguno")
    final_risk = tech_risk if risk_order.get(tech_risk, 0) >= risk_order.get(llm_risk, 0) else llm_risk
    result["riesgo_seguridad"] = final_risk

    if final_risk in ("medio", "alto"):
        result["cola_destino"] = "escalado_humano_inmediato"
        if final_risk == "alto" and result.get("urgencia") not in ("alta", "critica"):
            result["urgencia"] = "critica"

    # 3. Corte de servicio: la negación explícita gana al LLM
    outage_terms = [
        "cortado el servicio", "sin servicio", "se ha caido", "sin conexion",
        "corte de linea", "cortada la linea", "cortado el suministro",
    ]
    detected_outage = any(t in full_text for t in outage_terms)
    negated = _detect_negated_outage(full_text)

    if negated:
        # Override: si el texto niega el corte, no es un corte.
        result["corte_servicio"] = False
    elif detected_outage or result.get("corte_servicio") is True:
        result["corte_servicio"] = True
        result["cola_destino"] = "escalado_humano_inmediato"
        result["urgencia"] = "critica"

    # 4. Decision de salto a Cloud (bloqueado si hay PII o riesgo de seguridad)
    if result.get("confianza", 100) < CONFIDENCE_THRESHOLD:
        if result["contiene_pii"] or final_risk != "ninguno":
            result["ruta_ejecutada"] = "agente_prioritario"
        else:
            result["ruta_ejecutada"] = "cloud_escalado"

    return result


def process_item(item: Dict[str, Any], conn: sqlite3.Connection, use_cache: bool = True) -> Dict[str, Any]:
    start = time.perf_counter()
    h = compute_hash(
        {
            "model": OLLAMA_MODEL,
            "subject": item.get("subject", ""),
            "body": item.get("body", ""),
            "headers": item.get("headers", {}),
            "reply_to": item.get("reply_to", ""),
        }
    )

    if use_cache:
        row = conn.execute("SELECT result_json FROM classifications WHERE content_hash = ?", (h,)).fetchone()
        if row:
            cached = json.loads(row[0])
            cached["id"] = item.get("id", "LIVE")
            cached["latencia_ms"] = round((time.perf_counter() - start) * 1000, 1)
            cached["from_cache"] = True
            return cached

    full_text = f"{item.get('subject', '')} {item.get('body', '')}"
    pii_hits = detect_pii(full_text)
    sec_signals = analyze_security_signals(item)

    decision = apply_deterministic_rules(item, sec_signals, pii_hits)
    if decision is None:
        decision = classify_with_ollama(item, sec_signals)

    final_result = apply_governance_guardrails(item, decision, pii_hits, sec_signals)
    final_result["id"] = item.get("id", "LIVE")
    final_result["latencia_ms"] = round((time.perf_counter() - start) * 1000, 1)
    final_result["from_cache"] = False

    conn.execute(
        "INSERT OR REPLACE INTO classifications (content_hash, result_json, created_at) VALUES (?, ?, ?)",
        (h, json.dumps(final_result, ensure_ascii=False), time.time()),
    )
    conn.commit()
    return final_result


def fetch_golden() -> List[Dict[str, Any]]:
    if not GOLDEN_PATH.exists():
        print(f"[ERROR] No existe {GOLDEN_PATH}")
        sys.exit(1)
    items = []
    with open(GOLDEN_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def decode_mime_words(value: str) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded = []
    for text, enc in parts:
        if isinstance(text, bytes):
            decoded.append(text.decode(enc or "utf-8", errors="replace"))
        else:
            decoded.append(text)
    return "".join(decoded)


def fetch_live_imap() -> List[Dict[str, Any]]:
    host = os.getenv("IMAP_HOST")
    user = os.getenv("IMAP_USER")
    password = os.getenv("IMAP_PASSWORD")
    port = int(os.getenv("IMAP_PORT", "993"))
    folder = os.getenv("IMAP_FOLDER", "INBOX")
    limit = int(os.getenv("IMAP_LIMIT", "10"))

    if not all([host, user, password]):
        print("[ERROR] Configura IMAP_HOST, IMAP_USER e IMAP_PASSWORD en 02_clasificador/.env")
        sys.exit(1)

    mail = imaplib.IMAP4_SSL(host, port)
    mail.login(user, password)
    mail.select(folder)
    _, data = mail.search(None, "ALL")
    msg_ids = data[0].split()[-limit:]

    items = []
    for idx, mid in enumerate(msg_ids, 1):
        _, msg_data = mail.fetch(mid, "(RFC822)")
        msg = email.message_from_bytes(msg_data[0][1])
        subject = decode_mime_words(msg.get("Subject", ""))
        sender = decode_mime_words(msg.get("From", ""))
        reply_to = decode_mime_words(msg.get("Reply-To", ""))
        auth_results = msg.get("Authentication-Results", "").lower()

        body = ""
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == "text/plain":
                    payload = part.get_payload(decode=True)
                    if payload:
                        body = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
                        break
        else:
            payload = msg.get_payload(decode=True)
            if payload:
                body = payload.decode(msg.get_content_charset() or "utf-8", errors="replace")

        items.append(
            {
                "id": f"IMAP-{idx:03d}",
                "canal": "email",
                "from": sender,
                "reply_to": reply_to,
                "subject": subject,
                "body": body.strip(),
                "headers": {
                    "spf": "fail" if "spf=fail" in auth_results else ("pass" if "spf=pass" in auth_results else "none"),
                    "dkim": "fail" if "dkim=fail" in auth_results else ("pass" if "dkim=pass" in auth_results else "none"),
                    "dmarc": "fail" if "dmarc=fail" in auth_results else ("pass" if "dmarc=pass" in auth_results else "none"),
                },
            }
        )
    mail.logout()
    return items


def export_results(results: List[Dict[str, Any]]):
    with open(RESULTS_PATH, "w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


# ── FIX: Precarga del modelo para sacar el cold start de las latencias ──
def preload_model():
    print(f"[Precarga] Cargando {OLLAMA_MODEL} en memoria...", end=" ", flush=True)
    t0 = time.time()
    try:
        requests.post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json={
                "model": OLLAMA_MODEL,
                "prompt": "hi",
                "stream": False,
                "keep_alive": "10m",
                "options": {"num_predict": 1, "num_ctx": 128},
            },
            timeout=180,
        )
        print(f"OK ({time.time() - t0:.1f}s)")
    except Exception as e:
        print(f"FALLO: {e}")


def main():
    parser = argparse.ArgumentParser(description="Gatekeeper Local Classifier")
    parser.add_argument("--golden", action="store_true", help="Evalua sobre 01_harness/golden_set.jsonl")
    parser.add_argument("--live", action="store_true", help="Lee correos reales via IMAP")
    parser.add_argument("--no-cache", action="store_true", help="Ignora la cache SQLite")
    args = parser.parse_args()

    if not args.golden and not args.live:
        args.golden = True

    items = fetch_golden() if args.golden else fetch_live_imap()
    conn = init_cache()

    preload_model()  # ── FIX: warm-up antes del bucle

    results = []
    print(f"\nEjecutando Gatekeeper Local (modelo: {OLLAMA_MODEL}) sobre {len(items)} casos...\n")
    print(f"{'ID':<10} | {'COLA DESTINO':<26} | {'URGENCIA':<8} | {'PII':<5} | {'RIESGO':<7} | {'RUTA':<14} | {'MS':>6}")
    print("-" * 92)

    try:
        for item in items:
            res = process_item(item, conn, use_cache=not args.no_cache)
            results.append(res)
            print(
                f"{res['id']:<10} | {res['cola_destino']:<26} | {res['urgencia']:<8} | "
                f"{str(res['contiene_pii']):<5} | {res['riesgo_seguridad']:<7} | "
                f"{res['ruta_ejecutada']:<14} | {res['latencia_ms']:>6.1f}"
            )
    except requests.exceptions.ConnectionError:
        print("\n[ERROR] No se pudo conectar con Ollama en", OLLAMA_BASE_URL)
        print("Asegurate de tener Ollama abierto y haber ejecutado: ollama pull", OLLAMA_MODEL)
        sys.exit(1)
    except requests.exceptions.ReadTimeout:
        print(f"\n[ERROR] Ollama tardo mas de {OLLAMA_TIMEOUT}s en responder.")
        print("Consejo: ejecuta 'ollama run qwen2.5:1.5b hola' una vez para precargar el modelo o sube OLLAMA_TIMEOUT en .env.")
        sys.exit(1)
    finally:
        conn.close()

    export_results(results)
    print(f"\n[OK] Exportados {len(results)} resultados en {RESULTS_PATH}")


if __name__ == "__main__":
    main()
