import json
from dataclasses import dataclass
from typing import Literal


MatchField = Literal["subject", "sender", "body", "subject_body"]
ALLOWED_URGENCIES = {"baja", "media", "alta", "critica"}
ALLOWED_SECURITY_RISKS = {"ninguno", "bajo", "medio", "alto"}
MAX_GOLDEN_CASES = 500


@dataclass(frozen=True)
class QueueSpec:
    id: int
    name: str
    active: bool = True
    destination_configured: bool = False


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


@dataclass(frozen=True)
class RoutingDecision:
    queue_id: int | None
    queue_name: str | None
    rule_id: int | None
    rule_name: str | None
    destination_configured: bool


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
        if not isinstance(queue, str) or not queue.strip():
            errors.append(f"Línea {line_number}: «expected.cola_destino» no es válido.")
        if urgency not in ALLOWED_URGENCIES:
            errors.append(f"Línea {line_number}: «expected.urgencia» no es válido.")
        if risk not in ALLOWED_SECURITY_RISKS:
            errors.append(
                f"Línea {line_number}: «expected.riesgo_seguridad» no es válido."
            )
        if not isinstance(expected.get("corte_servicio"), bool):
            errors.append(
                f"Línea {line_number}: «expected.corte_servicio» no es válido."
            )
        if not isinstance(expected.get("contiene_pii"), bool):
            errors.append(f"Línea {line_number}: «expected.contiene_pii» no es válido.")

    if case_count == 0 and not errors:
        errors.append("El fichero no contiene casos.")
    return GoldenSetValidation(case_count, tuple(errors[:20]))
