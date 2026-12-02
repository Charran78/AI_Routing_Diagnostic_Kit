"""Pure metrics and report projections for local Golden Set evaluation."""

from dataclasses import dataclass
import json
import math
import statistics
from typing import Sequence

from enterprise.domain import (
    ALLOWED_ROUTE_OUTCOMES,
    ALLOWED_SECURITY_RISKS,
    ALLOWED_URGENCIES,
)

SAFE_DECISION_REASONS = frozenset(
    {
        "alias_cola_ambiguo",
        "autenticacion_fallida",
        "baja_confianza_detenido_en_local",
        "baja_confianza_con_restriccion_local",
        "corte_servicio_detectado",
        "corte_servicio_slm",
        "discrepancia_reply_to",
        "enlace_ip",
        "negacion_corte_servicio",
        "pii_detectada_bloqueo_cloud",
        "pii_requiere_revision_humana",
        "regla_determinista",
        "riesgo_seguridad_elevado",
        "sin_regla_coincidente",
        "slm_local",
        "slm_local_no_disponible",
        "slm_respuesta_invalida",
        "slm_url_no_valida",
        "cola_slm_desconocida",
        "cloud_bloqueado_por_politica",
    }
)


MetricLabel = str | bool | None


@dataclass(frozen=True)
class EvaluatedCase:
    case_id: str
    expected_queue: str
    expected_urgency: str
    expected_risk: str
    expected_pii: bool
    expected_outage: bool
    expected_route: str | None
    predicted_queue: str | None
    predicted_urgency: str
    predicted_risk: str
    predicted_pii: bool
    predicted_outage: bool
    predicted_route: str
    human_review_required: bool
    cloud_blocked: bool
    latency_ms: float
    decision_reasons: tuple[str, ...] = ()

    def to_report(self) -> dict[str, object]:
        expected: dict[str, MetricLabel] = {
            "cola_destino": self.expected_queue,
            "urgencia": self.expected_urgency,
            "riesgo_seguridad": self.expected_risk,
            "contiene_pii": self.expected_pii,
            "corte_servicio": self.expected_outage,
        }
        if self.expected_route is not None:
            expected["route"] = self.expected_route
        return {
            "case_id": self.case_id,
            "expected": expected,
            "predicted": {
                "cola_destino": self.predicted_queue,
                "urgencia": self.predicted_urgency,
                "riesgo_seguridad": self.predicted_risk,
                "contiene_pii": self.predicted_pii,
                "corte_servicio": self.predicted_outage,
                "route": self.predicted_route,
            },
            "human_review_required": self.human_review_required,
            "cloud_blocked": self.cloud_blocked,
            "latency_ms": round(self.latency_ms, 3),
        }


def _label_key(label: MetricLabel) -> tuple[str, str]:
    return (type(label).__name__, json.dumps(label, ensure_ascii=True))


def confusion_metrics(
    pairs: Sequence[tuple[MetricLabel, MetricLabel]],
    class_labels: Sequence[MetricLabel] = (),
) -> dict[str, object]:
    """Builds multiclass confusion and one-vs-rest metrics without dependencies."""
    labels = sorted(
        set(class_labels)
        | {actual for actual, _ in pairs}
        | {predicted for _, predicted in pairs},
        key=_label_key,
    )
    indices = {label: index for index, label in enumerate(labels)}
    matrix = [[0 for _ in labels] for _ in labels]
    for actual, predicted in pairs:
        matrix[indices[actual]][indices[predicted]] += 1

    total = len(pairs)
    per_class: list[dict[str, object]] = []
    for index, label in enumerate(labels):
        true_positive = matrix[index][index]
        false_positive = sum(
            matrix[actual_index][index]
            for actual_index in range(len(labels))
            if actual_index != index
        )
        false_negative = sum(
            matrix[index][predicted_index]
            for predicted_index in range(len(labels))
            if predicted_index != index
        )
        support = true_positive + false_negative
        true_negative = total - true_positive - false_positive - false_negative
        predicted_positive = true_positive + false_positive
        actual_negative = total - support

        precision_available = predicted_positive > 0
        specificity_available = actual_negative > 0
        per_class.append(
            {
                "label": label,
                "support": support,
                "support_status": "con_soporte" if support else "sin_soporte",
                "precision": {
                    "value": (
                        round(true_positive / predicted_positive, 4)
                        if precision_available
                        else None
                    ),
                    "available": precision_available,
                    "reason": None if precision_available else "sin_predicciones_positivas",
                },
                "specificity": {
                    "value": (
                        round(true_negative / actual_negative, 4)
                        if specificity_available
                        else None
                    ),
                    "available": specificity_available,
                    "reason": None if specificity_available else "sin_clases_negativas",
                },
            }
        )

    return {
        "sample_count": total,
        "confusion_matrix": {
            "labels": labels,
            "rows": "actual",
            "columns": "predicted",
            "values": matrix,
        },
        "per_class": per_class,
    }


def summarize_cases(
    cases: Sequence[EvaluatedCase],
    configured_queue_labels: Sequence[str],
) -> dict[str, object]:
    """Summarizes quality and routing without exposing source case content."""
    metric_specs: dict[str, tuple[str, str]] = {
        "urgency": ("expected_urgency", "predicted_urgency"),
        "security_risk": ("expected_risk", "predicted_risk"),
        "contains_pii": ("expected_pii", "predicted_pii"),
        "service_outage": ("expected_outage", "predicted_outage"),
    }
    metrics: dict[str, object] = {
        "queue": confusion_metrics(
            [(case.expected_queue, case.predicted_queue) for case in cases],
            configured_queue_labels,
        )
    }
    for metric_name, (expected_field, predicted_field) in metric_specs.items():
        metrics[metric_name] = confusion_metrics(
            [
                (
                    getattr(case, expected_field),
                    getattr(case, predicted_field),
                )
                for case in cases
            ],
            (
                (False, True)
                if metric_name in {"contains_pii", "service_outage"}
                else (
                    sorted(ALLOWED_URGENCIES)
                    if metric_name == "urgency"
                    else sorted(ALLOWED_SECURITY_RISKS)
                )
            ),
        )

    route_cases = [case for case in cases if case.expected_route is not None]
    route_metrics: dict[str, object]
    if route_cases:
        route_metrics = {
            "available": True,
            **confusion_metrics(
                [
                    (case.expected_route, case.predicted_route)
                    for case in route_cases
                ],
                sorted(ALLOWED_ROUTE_OUTCOMES),
            ),
        }
    else:
        route_metrics = {
            "available": False,
            "reason": "expected.route_not_provided",
            "sample_count": 0,
        }
    metrics["route"] = route_metrics

    route_counts = {
        route: sum(case.predicted_route == route for case in cases)
        for route in sorted(ALLOWED_ROUTE_OUTCOMES)
    }
    case_count = len(cases)
    sorted_latencies = sorted(case.latency_ms for case in cases)
    p95_index = max(0, math.ceil(0.95 * case_count) - 1)
    human_review_count = sum(case.human_review_required for case in cases)
    cloud_needed_count = route_counts["cloud_necesario"]
    any_escalation_count = sum(
        case.human_review_required or case.predicted_route == "cloud_necesario"
        for case in cases
    )
    escalation_reasons: dict[str, int] = {}
    for case in cases:
        if not (
            case.human_review_required
            or case.predicted_route == "cloud_necesario"
        ):
            continue
        for reason in case.decision_reasons:
            if reason in SAFE_DECISION_REASONS:
                escalation_reasons[reason] = escalation_reasons.get(reason, 0) + 1

    route_distribution = {
        route: {
            "count": count,
            "rate": round(count / case_count, 4) if case_count else None,
        }
        for route, count in route_counts.items()
    }

    return {
        "metrics": metrics,
        "route_distribution": route_distribution,
        "escalation": {
            "sample_count": case_count,
            "reasons": dict(sorted(escalation_reasons.items())),
            "human_review": {
                "count": human_review_count,
                "rate": (
                    round(human_review_count / case_count, 4) if case_count else None
                ),
            },
            "cloud_needed_stopped_locally": {
                "count": cloud_needed_count,
                "rate": (
                    round(cloud_needed_count / case_count, 4) if case_count else None
                ),
            },
            "any_escalation": {
                "count": any_escalation_count,
                "rate": (
                    round(any_escalation_count / case_count, 4) if case_count else None
                ),
            },
        },
        "latency": {
            "method": "time.perf_counter_ns wall-clock around evaluate_gatekeeper",
            "percentile_method": "nearest_rank",
            "sample_count": case_count,
            "total_ms": round(sum(case.latency_ms for case in cases), 3),
            "mean_ms": (
                round(sum(case.latency_ms for case in cases) / case_count, 3)
                if case_count
                else None
            ),
            "median_ms": (
                round(statistics.median(sorted_latencies), 3)
                if sorted_latencies
                else None
            ),
            "p95_ms": (
                round(sorted_latencies[p95_index], 3)
                if sorted_latencies
                else None
            ),
            "minimum_ms": (
                round(min(case.latency_ms for case in cases), 3) if cases else None
            ),
            "maximum_ms": (
                round(max(case.latency_ms for case in cases), 3) if cases else None
            ),
        },
        "tokens": {
            "available": False,
            "reason": "El adaptador local no expone uso observado de tokens.",
        },
        "cost": {
            "available": False,
            "reason": "No se mide facturación ni se aplican estimaciones de coste.",
        },
    }
