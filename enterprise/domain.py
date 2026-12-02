import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from enterprise.ports import LocalClassifierInput, LocalClassifierPort


MatchField = Literal["subject", "sender", "body", "subject_body"]
Channel = Literal["email", "llamada"]
Urgency = Literal["baja", "media", "alta", "critica"]
SecurityRisk = Literal["ninguno", "bajo", "medio", "alto"]
RouteOutcome = Literal[
    "regla_local",
    "slm_local",
    "revision_humana",
    "cloud_necesario",
]

ALLOWED_CHANNELS: frozenset[str] = frozenset({"email", "llamada"})
ALLOWED_URGENCIES = {"baja", "media", "alta", "critica"}
ALLOWED_SECURITY_RISKS = {"ninguno", "bajo", "medio", "alto"}
ALLOWED_ROUTE_OUTCOMES = {
    "regla_local",
    "slm_local",
    "revision_humana",
    "cloud_necesario",
}
MAX_GOLDEN_CASES = 500
DEFAULT_CONFIDENCE_THRESHOLD = 65
HUMAN_ESCALATION_SLUG = "escalado_humano_inmediato"

PII_PATTERNS: dict[str, re.Pattern[str]] = {
    "dni_nie": re.compile(r"\b([0-9]{8}[A-Za-z]|[XYZxyz][0-9]{7}[A-Za-z])\b"),
    "iban": re.compile(r"\b(ES|FR|DE|IT|PT|NL|BE|IE)[0-9]{2}[A-Z0-9]{11,30}\b"),
    "tarjeta": re.compile(
        r"\b(?:4[0-9]{12}(?:[0-9]{3})?|5[1-5][0-9]{14}|3[47][0-9]{13})\b"
    ),
    "telefono_es": re.compile(
        r"\b(?:\+34[\s-]?)?[6789][0-9]{2}[\s-]?[0-9]{3}[\s-]?[0-9]{3}\b"
    ),
}
_IP_LINK_PATTERN = re.compile(r"https?://\d+\.\d+\.\d+\.\d+")
_OUTAGE_NEGATIONS = (
    "no esta caido",
    "no se ha caido",
    "no esta cortado",
    "no hay corte",
    "no es un corte",
    "no esta sin servicio",
    "no hemos perdido el servicio",
    "no es un corte total",
    "no hay corte total",
)
_OUTAGE_TERMS = (
    "cortado el servicio",
    "sin servicio",
    "se ha caido",
    "sin conexion",
    "corte de linea",
    "cortada la linea",
    "cortado el suministro",
)
_RISK_ORDER: dict[SecurityRisk, int] = {
    "ninguno": 0,
    "bajo": 1,
    "medio": 2,
    "alto": 3,
}


@dataclass(frozen=True)
class QueueSpec:
    id: int
    name: str
    active: bool = True
    destination_configured: bool = False
    slug: str = ""


@dataclass(frozen=True)
class RuleSpec:
    id: int
    name: str
    match_field: MatchField
    match_value: str
    queue_id: int
    priority: int = 100
    active: bool = True


@dataclass(frozen=True)
class RoutingRequest:
    subject: str
    sender: str
    body: str
    channel: Channel = "email"
    reply_to: str = ""
    spf: str = "none"
    dkim: str = "none"
    dmarc: str = "none"


@dataclass(frozen=True)
class RoutingDecision:
    queue_id: int | None
    queue_name: str | None
    rule_id: int | None
    rule_name: str | None
    destination_configured: bool


@dataclass(frozen=True)
class SecuritySignals:
    spf: str
    dkim: str
    dmarc: str
    reply_mismatch: bool
    ip_link: bool
    auth_fail: bool
    computed_risk: SecurityRisk
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class GatekeeperDecision:
    queue_id: int | None
    queue_name: str | None
    queue_slug: str | None
    rule_id: int | None
    rule_name: str | None
    destination_configured: bool
    route_outcome: RouteOutcome
    action_executed: str
    human_review_required: bool
    cloud_blocked: bool
    urgency: Urgency
    service_outage: bool
    contains_pii: bool
    pii_types: tuple[str, ...]
    security_risk: SecurityRisk
    confidence: int
    reasons: tuple[str, ...]
    short_summary: str = ""


@dataclass(frozen=True)
class GoldenSetValidation:
    case_count: int
    errors: tuple[str, ...]

    @property
    def is_valid(self) -> bool:
        return self.case_count > 0 and not self.errors


def evaluate_rules(
    request: RoutingRequest,
    rules: list[RuleSpec],
    queues: list[QueueSpec],
) -> RoutingDecision:
    """Evalúa coincidencias simples sin ORM, red ni efectos secundarios."""
    active_queues = {queue.id: queue for queue in queues if queue.active}
    values = {
        "subject": request.subject.casefold(),
        "sender": request.sender.casefold(),
        "body": request.body.casefold(),
    }

    for rule in sorted(rules, key=lambda item: (item.priority, item.id)):
        queue = active_queues.get(rule.queue_id)
        terms = tuple(
            term.strip().casefold()
            for term in rule.match_value.split(",")
            if term.strip()
        )
        fields = (
            ("subject", "body")
            if rule.match_field == "subject_body"
            else (rule.match_field,)
        )
        if (
            rule.active
            and queue is not None
            and terms
            and any(
                field in values
                and any(term in values[field] for term in terms)
                for field in fields
            )
        ):
            return RoutingDecision(
                queue_id=queue.id,
                queue_name=queue.name,
                rule_id=rule.id,
                rule_name=rule.name,
                destination_configured=queue.destination_configured,
            )

    return RoutingDecision(None, None, None, None, False)


def _normalize_ascii_lower(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return without_marks.casefold()


def _normalize_queue_slug(slug: str) -> str:
    return slug.strip().casefold().replace("-", "_")


def detect_pii(text: str) -> tuple[str, ...]:
    """Detecta patrones deterministas de PII en texto sin almacenarlo."""
    return tuple(
        label for label, pattern in PII_PATTERNS.items() if pattern.search(text)
    )


def analyze_security_signals(request: RoutingRequest) -> SecuritySignals:
    """Evalúa señales deterministas de suplantación o enlaces sospechosos."""
    spf = request.spf.strip().casefold() or "none"
    dkim = request.dkim.strip().casefold() or "none"
    dmarc = request.dmarc.strip().casefold() or "none"

    sender = request.sender.strip().casefold()
    reply_to = request.reply_to.strip().casefold()
    body_lower = _normalize_ascii_lower(request.body)

    sender_domain = sender.split("@")[-1] if "@" in sender else ""
    reply_domain = reply_to.split("@")[-1] if "@" in reply_to else ""

    reply_mismatch = bool(
        sender_domain and reply_domain and sender_domain != reply_domain
    )
    ip_link = bool(_IP_LINK_PATTERN.search(request.body))
    auth_fail = spf in {"fail", "softfail"} or dmarc == "fail"

    reasons: list[str] = []
    if auth_fail:
        reasons.append("autenticacion_fallida")
    if ip_link:
        reasons.append("enlace_ip")
    if reply_mismatch:
        reasons.append("discrepancia_reply_to")

    risk: SecurityRisk = "ninguno"
    if (
        auth_fail
        or ip_link
        or (
            reply_mismatch
            and any(
                term in body_lower for term in ("cuenta", "factura", "transferencia")
            )
        )
    ):
        risk = "alto"
    elif reply_mismatch:
        risk = "medio"

    return SecuritySignals(
        spf=spf,
        dkim=dkim,
        dmarc=dmarc,
        reply_mismatch=reply_mismatch,
        ip_link=ip_link,
        auth_fail=auth_fail,
        computed_risk=risk,
        reasons=tuple(reasons),
    )


def detect_negated_outage(text: str) -> bool:
    """Detecta si el texto niega explícitamente un corte total de servicio."""
    normalized = _normalize_ascii_lower(text)
    return any(negation in normalized for negation in _OUTAGE_NEGATIONS)


def detect_outage(text: str) -> bool:
    """Detecta afirmaciones de corte sin dejar que otra cláusula las anule."""
    normalized = _normalize_ascii_lower(text)
    for negation in _OUTAGE_NEGATIONS:
        normalized = normalized.replace(negation, " ")
    return any(term in normalized for term in _OUTAGE_TERMS)


def _find_queue_by_slug(
    queues_by_slug: dict[str, QueueSpec],
    slug: str,
) -> QueueSpec | None:
    return queues_by_slug.get(_normalize_queue_slug(slug))


def _build_human_review_decision(
    *,
    target_queue: QueueSpec | None,
    fallback_slug: str | None = HUMAN_ESCALATION_SLUG,
    route_outcome: RouteOutcome = "revision_humana",
    cloud_blocked: bool = True,
    urgency: Urgency,
    service_outage: bool,
    contains_pii: bool,
    pii_types: tuple[str, ...],
    security_risk: SecurityRisk,
    confidence: int,
    reasons: list[str],
    short_summary: str = "",
) -> GatekeeperDecision:
    return GatekeeperDecision(
        queue_id=target_queue.id if target_queue else None,
        queue_name=target_queue.name if target_queue else None,
        queue_slug=target_queue.slug if target_queue else fallback_slug,
        rule_id=None,
        rule_name=None,
        destination_configured=(
            target_queue.destination_configured if target_queue else False
        ),
        route_outcome=route_outcome,
        action_executed="simulacion",
        human_review_required=True,
        cloud_blocked=cloud_blocked,
        urgency=urgency,
        service_outage=service_outage,
        contains_pii=contains_pii,
        pii_types=pii_types,
        security_risk=security_risk,
        confidence=confidence,
        reasons=tuple(dict.fromkeys(reasons)),
        short_summary=short_summary[:200],
    )


def evaluate_gatekeeper(
    request: RoutingRequest,
    rules: list[RuleSpec],
    queues: list[QueueSpec],
    *,
    slm_classifier: LocalClassifierPort | None = None,
    confidence_threshold: int = DEFAULT_CONFIDENCE_THRESHOLD,
    require_human_on_pii: bool = False,
    require_human_on_medium_security: bool = True,
) -> GatekeeperDecision:
    """Evalúa reglas deterministas, señales de riesgo/PII, SLM local y guardrails."""
    full_text = f"{request.subject} {request.body}"
    pii_types = detect_pii(full_text)
    contains_pii = bool(pii_types)
    sec_signals = analyze_security_signals(request)
    negated_outage = detect_negated_outage(full_text)
    detected_outage = detect_outage(full_text)

    active_queues = [queue for queue in queues if queue.active]
    queues_by_id = {queue.id: queue for queue in active_queues}
    queues_by_slug_candidates: dict[str, list[QueueSpec]] = {}
    for queue in active_queues:
        if queue.slug.strip():
            normalized_slug = _normalize_queue_slug(queue.slug)
            queues_by_slug_candidates.setdefault(normalized_slug, []).append(queue)
    ambiguous_queue_slugs = {
        slug
        for slug, candidates in queues_by_slug_candidates.items()
        if len(candidates) > 1
    }
    queues_by_slug = {
        slug: candidates[0]
        for slug, candidates in queues_by_slug_candidates.items()
        if len(candidates) == 1
    }
    escalation_queue = _find_queue_by_slug(queues_by_slug, HUMAN_ESCALATION_SLUG)

    reasons: list[str] = list(sec_signals.reasons)
    if contains_pii:
        reasons.append("pii_detectada_bloqueo_cloud")
    if negated_outage and not detected_outage:
        reasons.append("negacion_corte_servicio")
    if detected_outage:
        reasons.append("corte_servicio_detectado")

    escalating_risks = (
        {"medio", "alto"} if require_human_on_medium_security else {"alto"}
    )
    hard_escalation = (
        sec_signals.computed_risk in escalating_risks
        or detected_outage
        or (require_human_on_pii and contains_pii)
    )
    if require_human_on_pii and contains_pii:
        reasons.append("pii_requiere_revision_humana")

    if not hard_escalation:
        rule_match = evaluate_rules(request, rules, active_queues)
        if rule_match.rule_id is not None and rule_match.queue_id is not None:
            matched_queue = queues_by_id.get(rule_match.queue_id)
            reasons.append("regla_determinista")
            return GatekeeperDecision(
                queue_id=rule_match.queue_id,
                queue_name=rule_match.queue_name,
                queue_slug=matched_queue.slug if matched_queue else None,
                rule_id=rule_match.rule_id,
                rule_name=rule_match.rule_name,
                destination_configured=rule_match.destination_configured,
                route_outcome="regla_local",
                action_executed="simulacion",
                human_review_required=False,
                cloud_blocked=contains_pii or sec_signals.computed_risk != "ninguno",
                urgency="baja",
                service_outage=False,
                contains_pii=contains_pii,
                pii_types=pii_types,
                security_risk=sec_signals.computed_risk,
                confidence=100,
                reasons=tuple(dict.fromkeys(reasons)),
            )

    if hard_escalation:
        urgency: Urgency = (
            "critica"
            if detected_outage or sec_signals.computed_risk == "alto"
            else "alta"
        )
        return _build_human_review_decision(
            target_queue=escalation_queue,
            urgency=urgency,
            service_outage=detected_outage,
            contains_pii=contains_pii,
            pii_types=pii_types,
            security_risk=sec_signals.computed_risk,
            confidence=100,
            reasons=reasons,
        )

    if slm_classifier is None:
        reasons.append("sin_regla_coincidente")
        return _build_human_review_decision(
            target_queue=None,
            fallback_slug=None,
            cloud_blocked=contains_pii or sec_signals.computed_risk != "ninguno",
            urgency="baja",
            service_outage=False,
            contains_pii=contains_pii,
            pii_types=pii_types,
            security_risk=sec_signals.computed_risk,
            confidence=0,
            reasons=reasons,
        )

    if ambiguous_queue_slugs:
        reasons.append("alias_cola_ambiguo")
    allowed_slugs_list = list(queues_by_slug)
    if HUMAN_ESCALATION_SLUG not in ambiguous_queue_slugs:
        allowed_slugs_list.append(HUMAN_ESCALATION_SLUG)
    allowed_slugs = tuple(dict.fromkeys(allowed_slugs_list))
    slm_result = slm_classifier.classify(
        LocalClassifierInput(
            channel=request.channel,
            subject=request.subject,
            body=request.body,
            allowed_queues=allowed_slugs,
        )
    )

    if slm_result.unavailable or slm_result.parse_error:
        failure_reason = slm_result.error_reason or (
            "slm_local_no_disponible"
            if slm_result.unavailable
            else "slm_respuesta_invalida"
        )
        reasons.append(failure_reason)
        return _build_human_review_decision(
            target_queue=escalation_queue,
            urgency="media",
            service_outage=False,
            contains_pii=contains_pii,
            pii_types=pii_types,
            security_risk=sec_signals.computed_risk,
            confidence=0,
            reasons=reasons,
        )

    slm_risk: SecurityRisk = (
        slm_result.security_risk  # type: ignore[assignment]
        if slm_result.security_risk in ALLOWED_SECURITY_RISKS
        else "ninguno"
    )
    final_risk: SecurityRisk = (
        sec_signals.computed_risk
        if _RISK_ORDER[sec_signals.computed_risk] >= _RISK_ORDER[slm_risk]
        else slm_risk
    )
    final_urgency: Urgency = (
        slm_result.urgency  # type: ignore[assignment]
        if slm_result.urgency in ALLOWED_URGENCIES
        else "media"
    )
    final_outage = (
        False
        if negated_outage and not detected_outage
        else bool(slm_result.service_outage)
    )
    confidence = max(0, min(100, int(slm_result.confidence)))
    matched_queue = _find_queue_by_slug(queues_by_slug, slm_result.queue_slug)

    if final_risk in escalating_risks:
        reasons.append("riesgo_seguridad_elevado")
        if final_risk == "alto" and final_urgency not in {"alta", "critica"}:
            final_urgency = "critica"
        return _build_human_review_decision(
            target_queue=escalation_queue,
            urgency=final_urgency,
            service_outage=final_outage,
            contains_pii=contains_pii,
            pii_types=pii_types,
            security_risk=final_risk,
            confidence=confidence,
            reasons=reasons,
            short_summary=slm_result.short_summary,
        )

    if final_outage:
        reasons.append("corte_servicio_slm")
        return _build_human_review_decision(
            target_queue=escalation_queue,
            urgency="critica",
            service_outage=True,
            contains_pii=contains_pii,
            pii_types=pii_types,
            security_risk=final_risk,
            confidence=confidence,
            reasons=reasons,
            short_summary=slm_result.short_summary,
        )

    if confidence < confidence_threshold:
        if contains_pii or final_risk != "ninguno":
            reasons.append("baja_confianza_con_restriccion_local")
            return _build_human_review_decision(
                target_queue=escalation_queue,
                urgency=final_urgency,
                service_outage=False,
                contains_pii=contains_pii,
                pii_types=pii_types,
                security_risk=final_risk,
                confidence=confidence,
                reasons=reasons,
                short_summary=slm_result.short_summary,
            )
        reasons.append("baja_confianza_detenido_en_local")
        return _build_human_review_decision(
            target_queue=matched_queue,
            fallback_slug=slm_result.queue_slug,
            route_outcome="cloud_necesario",
            urgency=final_urgency,
            service_outage=False,
            contains_pii=False,
            pii_types=(),
            security_risk="ninguno",
            confidence=confidence,
            reasons=reasons,
            short_summary=slm_result.short_summary,
        )

    if matched_queue is None:
        reasons.append("cola_slm_desconocida")
        return _build_human_review_decision(
            target_queue=escalation_queue,
            urgency=final_urgency,
            service_outage=False,
            contains_pii=contains_pii,
            pii_types=pii_types,
            security_risk=final_risk,
            confidence=confidence,
            reasons=reasons,
            short_summary=slm_result.short_summary,
        )

    reasons.append("slm_local")
    return GatekeeperDecision(
        queue_id=matched_queue.id,
        queue_name=matched_queue.name,
        queue_slug=matched_queue.slug,
        rule_id=None,
        rule_name=None,
        destination_configured=matched_queue.destination_configured,
        route_outcome="slm_local",
        action_executed="simulacion",
        human_review_required=False,
        cloud_blocked=contains_pii or final_risk != "ninguno",
        urgency=final_urgency,
        service_outage=False,
        contains_pii=contains_pii,
        pii_types=pii_types,
        security_risk=final_risk,
        confidence=confidence,
        reasons=tuple(dict.fromkeys(reasons)),
        short_summary=slm_result.short_summary[:200],
    )


def validate_golden_jsonl(content: str) -> GoldenSetValidation:
    """Valida estructura básica sin conservar contenido del fichero."""
    errors: list[str] = []
    seen_ids: set[str] = set()
    case_count = 0

    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        if not raw_line.strip():
            continue
        if case_count >= MAX_GOLDEN_CASES:
            errors.append(f"Máximo {MAX_GOLDEN_CASES} casos.")
            break
        try:
            record: object = json.loads(raw_line)
        except json.JSONDecodeError:
            errors.append(f"Línea {line_number}: JSON no válido.")
            continue

        if not isinstance(record, dict):
            errors.append(f"Línea {line_number}: cada caso debe ser un objeto JSON.")
            continue

        case_count += 1
        case_id = record.get("id")
        if not isinstance(case_id, str) or not case_id.strip():
            errors.append(f"Línea {line_number}: falta un id de texto.")
        elif case_id in seen_ids:
            errors.append(f"Línea {line_number}: id duplicado.")
        else:
            seen_ids.add(case_id)

        for field in ("canal", "from", "reply_to", "subject", "body"):
            value = record.get(field)
            if value is not None and not isinstance(value, str):
                errors.append(f"Línea {line_number}: «{field}» debe ser texto.")
                break

        headers = record.get("headers")
        if headers is not None and not isinstance(headers, dict):
            errors.append(f"Línea {line_number}: «headers» debe ser un objeto.")

        expected = record.get("expected")
        if not isinstance(expected, dict):
            errors.append(f"Línea {line_number}: falta el objeto «expected».")
            continue
        queue = expected.get("cola_destino")
        urgency = expected.get("urgencia")
        risk = expected.get("riesgo_seguridad")
        if not isinstance(queue, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", queue):
            errors.append(f"Línea {line_number}: «expected.cola_destino» no es válido.")
        if not isinstance(urgency, str) or urgency not in ALLOWED_URGENCIES:
            errors.append(f"Línea {line_number}: «expected.urgencia» no es válido.")
        if not isinstance(risk, str) or risk not in ALLOWED_SECURITY_RISKS:
            errors.append(
                f"Línea {line_number}: «expected.riesgo_seguridad» no es válido."
            )
        if not isinstance(expected.get("corte_servicio"), bool):
            errors.append(
                f"Línea {line_number}: «expected.corte_servicio» no es válido."
            )
        if not isinstance(expected.get("contiene_pii"), bool):
            errors.append(f"Línea {line_number}: «expected.contiene_pii» no es válido.")
        if "route" in expected:
            route = expected["route"]
            if not isinstance(route, str) or route not in ALLOWED_ROUTE_OUTCOMES:
                errors.append(f"Línea {line_number}: «expected.route» no es válido.")

        channel = record.get("canal")
        if isinstance(channel, str) and channel not in ALLOWED_CHANNELS:
            errors.append(f"Línea {line_number}: «canal» no es válido.")

        headers = record.get("headers")
        if isinstance(headers, dict):
            for auth_header in ("spf", "dkim", "dmarc"):
                if auth_header in headers and not isinstance(
                    headers[auth_header], str
                ):
                    errors.append(
                        f"Línea {line_number}: «headers.{auth_header}» debe ser texto."
                    )

    if case_count == 0 and not errors:
        errors.append("El fichero no contiene casos.")
    return GoldenSetValidation(case_count, tuple(errors[:20]))
