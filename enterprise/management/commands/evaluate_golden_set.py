"""Evaluate a validated Golden Set locally and write a redacted JSON report."""

from argparse import ArgumentParser
from datetime import datetime, timezone
import ctypes
import hashlib
import hmac
import json
import os
from pathlib import Path
import platform
import time
from typing import cast

from django import get_version
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.db.utils import DatabaseError

from enterprise.adapters import OllamaLocalClassifier
from enterprise.domain import (
    ALLOWED_ROUTE_OUTCOMES,
    Channel,
    MAX_GOLDEN_CASES,
    QueueSpec,
    RoutingRequest,
    RuleSpec,
    evaluate_gatekeeper,
    validate_golden_jsonl,
)
from enterprise.evaluation import EvaluatedCase, summarize_cases
from enterprise.models import RoutingPolicy, RoutingQueue, RoutingRule
from enterprise.uploads import MAX_GOLDEN_SET_BYTES


CODE_SCHEMA_VERSION = "enterprise.evaluate_golden_set.v1.1"
REPORT_SCHEMA_VERSION = "1.1"
SOURCE_FILES = (
    "enterprise/domain.py",
    "enterprise/evaluation.py",
    "enterprise/adapters.py",
    "enterprise/models.py",
    "enterprise/ports.py",
    "enterprise/management/commands/evaluate_golden_set.py",
)


def _normalize_queue_label(slug: str) -> str:
    return slug.casefold().replace("-", "_")


def _ensure_distinct_queue_labels(queues: list[QueueSpec]) -> None:
    labels: dict[str, str] = {}
    for queue in queues:
        if not queue.slug.strip():
            continue
        normalized = _normalize_queue_label(queue.slug)
        existing = labels.get(normalized)
        if existing is not None and existing != queue.slug:
            raise CommandError(
                "La configuración tiene slugs de cola ambiguos; "
                "resuelve la colisión antes de evaluar."
            )
        labels[normalized] = queue.slug


def _is_network_path(path: Path) -> bool:
    path_text = str(path)
    if path_text.startswith(("\\\\", "//")):
        return True
    if os.name != "nt":
        return False

    drive, _ = os.path.splitdrive(str(path.expanduser().absolute()))
    if not drive:
        return False
    try:
        get_drive_type = ctypes.WinDLL(
            "kernel32",
            use_last_error=True,
        ).GetDriveTypeW
        get_drive_type.argtypes = [ctypes.c_wchar_p]
        get_drive_type.restype = ctypes.c_uint
        return get_drive_type(f"{drive}\\") == 4
    except (AttributeError, OSError):
        raise CommandError(
            "No se pudo verificar que la ruta esté en una unidad local."
        ) from None


def _default_report_path() -> Path:
    if os.name == "nt":
        state_root = Path(
            os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
        )
    else:
        state_root = Path(
            os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))
        )
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return (
        state_root
        / "ai-routing-enterprise"
        / "reports"
        / f"golden-set-evaluation-{timestamp}.json"
    )


def _read_dataset(path: Path) -> tuple[bytes, list[dict[str, object]]]:
    if _is_network_path(path):
        raise CommandError("La ruta del dataset debe ser local, no una unidad de red.")
    try:
        resolved_path = path.expanduser().resolve()
        if _is_network_path(resolved_path):
            raise CommandError(
                "La ruta del dataset debe ser local, no una unidad de red."
            )
        with resolved_path.open("rb") as dataset_file:
            raw_content = dataset_file.read(MAX_GOLDEN_SET_BYTES + 1)
    except CommandError:
        raise
    except OSError:
        raise CommandError("No se pudo leer el dataset de entrada.") from None
    if len(raw_content) > MAX_GOLDEN_SET_BYTES:
        raise CommandError("El dataset supera el límite de 2 MiB.")
    try:
        content = raw_content.decode("utf-8")
    except UnicodeDecodeError:
        raise CommandError("El dataset debe estar codificado en UTF-8.") from None

    validation = validate_golden_jsonl(content)
    if not validation.is_valid:
        safe_errors = " ".join(validation.errors)
        raise CommandError(f"Dataset JSONL no válido: {safe_errors}")

    records: list[dict[str, object]] = []
    for line in content.splitlines():
        if line.strip():
            parsed = json.loads(line)
            records.append(cast(dict[str, object], parsed))
    if len(records) > MAX_GOLDEN_CASES:
        raise CommandError(f"El dataset supera el límite de {MAX_GOLDEN_CASES} casos.")
    return raw_content, records


def _load_configuration() -> tuple[list[QueueSpec], list[RuleSpec], RoutingPolicy]:
    try:
        queues = [
            QueueSpec(
                id=queue.pk,
                name=queue.name,
                active=queue.active,
                destination_configured=bool(queue.email_destination.strip()),
                slug=queue.slug,
            )
            for queue in RoutingQueue.objects.order_by("pk")
        ]
        rules = [
            RuleSpec(
                id=rule.pk,
                name=rule.name,
                match_field=cast(str, rule.match_field),
                match_value=rule.match_value,
                queue_id=rule.queue_id,
                priority=rule.priority,
                active=rule.active,
            )
            for rule in RoutingRule.objects.order_by("priority", "pk")
        ]
        policy = RoutingPolicy.objects.filter(pk=1).first() or RoutingPolicy(
            pk=1,
            confidence_threshold=65,
            require_human_on_pii=False,
            require_human_on_medium_security=True,
        )
    except DatabaseError:
        raise CommandError(
            "No se pudo leer la configuración Enterprise; comprueba la base de datos."
        ) from None
    return queues, rules, policy


def _configuration_metadata(
    queues: list[QueueSpec],
    rules: list[RuleSpec],
    policy: RoutingPolicy,
) -> tuple[str, dict[str, object]]:
    canonical_configuration = {
        "queues": [
            {
                "id": queue.id,
                "name": queue.name,
                "slug": queue.slug,
                "active": queue.active,
                "destination_configured": queue.destination_configured,
            }
            for queue in queues
        ],
        "rules": [
            {
                "id": rule.id,
                "name": rule.name,
                "match_field": rule.match_field,
                "match_value": rule.match_value,
                "queue_id": rule.queue_id,
                "priority": rule.priority,
                "active": rule.active,
            }
            for rule in rules
        ],
        "policy": {
            "confidence_threshold": policy.confidence_threshold,
            "require_human_on_pii": policy.require_human_on_pii,
            "require_human_on_medium_security": (
                policy.require_human_on_medium_security
            ),
        },
    }
    canonical_json = json.dumps(
        canonical_configuration,
        sort_keys=True,
        ensure_ascii=True,
        separators=(",", ":"),
    )
    fingerprint = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        canonical_json.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    summary: dict[str, object] = {
        "fingerprint_hmac_sha256": fingerprint,
        "queue_count": len(queues),
        "active_queue_count": sum(queue.active for queue in queues),
        "rule_count": len(rules),
        "active_rule_count": sum(rule.active for rule in rules),
        **canonical_configuration["policy"],
    }
    return fingerprint, summary


def _source_fingerprint() -> str:
    fingerprint = hashlib.sha256()
    for relative_path in SOURCE_FILES:
        source_path = Path(settings.BASE_DIR) / relative_path
        try:
            content = source_path.read_bytes()
        except OSError:
            raise CommandError(
                "No se pudo calcular la huella del código de evaluación."
            ) from None
        fingerprint.update(relative_path.encode("utf-8"))
        fingerprint.update(b"\0")
        fingerprint.update(hashlib.sha256(content).digest())
    return fingerprint.hexdigest()


def _enterprise_schema_version() -> list[str]:
    try:
        return sorted(
            name
            for app_label, name in MigrationRecorder(connection).applied_migrations()
            if app_label == "enterprise"
        )
    except DatabaseError:
        raise CommandError(
            "No se pudo comprobar el esquema Enterprise aplicado."
        ) from None


def _validate_output_path(output: Path, input_path: Path) -> Path:
    if _is_network_path(output):
        raise CommandError("La ruta de salida debe ser local, no una unidad de red.")
    if output.suffix.casefold() != ".json":
        raise CommandError("La ruta de salida debe terminar en .json.")
    if output.exists() or output.is_symlink():
        raise CommandError("La ruta de salida ya existe; no se sobrescriben informes.")
    try:
        resolved_output = output.expanduser().resolve()
        resolved_input = input_path.expanduser().resolve()
        resolved_project = Path(settings.BASE_DIR).resolve()
    except (OSError, RuntimeError):
        raise CommandError("No se pudo resolver la ruta local de salida.") from None
    if _is_network_path(resolved_output) or _is_network_path(resolved_input):
        raise CommandError("La entrada y la salida deben estar en rutas locales.")
    if resolved_output == resolved_input:
        raise CommandError("La salida no puede reemplazar al dataset de entrada.")
    if resolved_output == resolved_project or resolved_project in resolved_output.parents:
        raise CommandError("La salida debe estar fuera del repositorio del proyecto.")
    if os.path.lexists(resolved_output):
        raise CommandError("La ruta de salida ya existe; no se sobrescriben informes.")
    return resolved_output


def _write_report(path: Path, report: dict[str, object]) -> None:
    try:
        serialized = json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        ).encode("utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        try:
            with os.fdopen(descriptor, "wb") as report_file:
                report_file.write(serialized)
                report_file.flush()
                os.fsync(report_file.fileno())
        except OSError:
            path.unlink(missing_ok=True)
            raise
    except FileExistsError:
        raise CommandError("La ruta de salida ya existe; no se sobrescriben informes.") from None
    except OSError:
        raise CommandError("No se pudo guardar el informe local.") from None


class Command(BaseCommand):
    help = "Evalúa un Golden Set local y genera un informe JSON sin contenido fuente."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--input",
            required=True,
            help="Ruta de entrada JSONL del Golden Set (máximo 2 MiB y 500 casos).",
        )
        parser.add_argument(
            "--output",
            default=str(_default_report_path()),
            help="Ruta local de salida .json; por defecto queda fuera del repositorio.",
        )
        parser.add_argument(
            "--use-slm",
            action="store_true",
            help="Permite inferencia opcional mediante Ollama en loopback.",
        )

    def handle(
        self,
        *args: object,
        input: str,
        output: str,
        use_slm: bool = False,
        **options: object,
    ) -> None:
        input_path = Path(input).expanduser()
        output_path = _validate_output_path(Path(output), input_path)
        raw_dataset, records = _read_dataset(input_path)
        queues, rules, policy = _load_configuration()
        config_fingerprint, config_summary = _configuration_metadata(
            queues,
            rules,
            policy,
        )
        _ensure_distinct_queue_labels(queues)

        classifier: OllamaLocalClassifier | None = None
        if use_slm:
            try:
                classifier = OllamaLocalClassifier()
            except (TypeError, ValueError):
                raise CommandError(
                    "La configuración de Ollama local no es válida."
                ) from None

        evaluated_cases: list[EvaluatedCase] = []
        for index, record in enumerate(records, start=1):
            expected = cast(dict[str, object], record["expected"])
            headers = cast(dict[str, object], record.get("headers") or {})
            try:
                request = RoutingRequest(
                    subject=cast(str, record.get("subject") or ""),
                    sender=cast(str, record.get("from") or ""),
                    body=cast(str, record.get("body") or ""),
                    channel=cast(Channel, record.get("canal") or "email"),
                    reply_to=cast(str, record.get("reply_to") or ""),
                    spf=cast(str, headers.get("spf") or "none"),
                    dkim=cast(str, headers.get("dkim") or "none"),
                    dmarc=cast(str, headers.get("dmarc") or "none"),
                )
                started = time.perf_counter_ns()
                decision = evaluate_gatekeeper(
                    request,
                    rules,
                    queues,
                    slm_classifier=classifier,
                    confidence_threshold=policy.confidence_threshold,
                    require_human_on_pii=policy.require_human_on_pii,
                    require_human_on_medium_security=(
                        policy.require_human_on_medium_security
                    ),
                )
                latency_ms = (time.perf_counter_ns() - started) / 1_000_000
            except (TypeError, ValueError):
                raise CommandError(
                    "Falló la evaluación local; no se generó ningún informe."
                ) from None

            evaluated_cases.append(
                EvaluatedCase(
                    case_id=f"case-{index:04d}",
                    expected_queue=_normalize_queue_label(
                        cast(str, expected["cola_destino"])
                    ),
                    expected_urgency=cast(str, expected["urgencia"]),
                    expected_risk=cast(str, expected["riesgo_seguridad"]),
                    expected_pii=cast(bool, expected["contiene_pii"]),
                    expected_outage=cast(bool, expected["corte_servicio"]),
                    expected_route=cast(str | None, expected.get("route")),
                    predicted_queue=(
                        _normalize_queue_label(decision.queue_slug)
                        if decision.queue_slug
                        else None
                    ),
                    predicted_urgency=decision.urgency,
                    predicted_risk=decision.security_risk,
                    predicted_pii=decision.contains_pii,
                    predicted_outage=decision.service_outage,
                    predicted_route=decision.route_outcome,
                    human_review_required=decision.human_review_required,
                    cloud_blocked=decision.cloud_blocked,
                    latency_ms=latency_ms,
                    decision_reasons=decision.reasons,
                )
            )

        metrics = summarize_cases(
            evaluated_cases,
            [_normalize_queue_label(queue.slug) for queue in queues],
        )
        model_metadata: dict[str, object] = (
            {
                "provider": "ollama_loopback",
                "enabled": True,
                "configured_model": classifier.model,
                "endpoint_policy": "loopback_only",
                "artifact_digest": {
                    "available": False,
                    "reason": "El adaptador no consulta un digest inmutable de Ollama.",
                },
            }
            if classifier is not None
            else {
                "provider": None,
                "enabled": False,
                "configured_model": None,
            }
        )
        schema_migrations = _enterprise_schema_version()
        report: dict[str, object] = {
            "report_schema_version": REPORT_SCHEMA_VERSION,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "dataset": {
                "fingerprint_hmac_sha256": hmac.new(
                    settings.SECRET_KEY.encode("utf-8"),
                    raw_dataset,
                    hashlib.sha256,
                ).hexdigest(),
                "case_count": len(evaluated_cases),
            },
            "configuration": config_summary,
            "model": model_metadata,
            "code_schema": {
                "evaluation_code": CODE_SCHEMA_VERSION,
                "python_version": platform.python_version(),
                "django_version": get_version(),
                "enterprise_applied_migrations": schema_migrations,
                "source_fingerprint_sha256": _source_fingerprint(),
            },
            "privacy": {
                "source_text_in_report": False,
                "source_ids_in_report": False,
                "case_id_method": "sequential_per_report",
                "cloud_inference": False,
            },
            "cases": [case.to_report() for case in evaluated_cases],
            **metrics,
            "configuration_fingerprint_hmac_sha256": config_fingerprint,
            "available_routes": sorted(ALLOWED_ROUTE_OUTCOMES),
        }
        _write_report(output_path, report)
        self.stdout.write(
            self.style.SUCCESS(
                f"Informe local generado: {len(evaluated_cases)} casos evaluados."
            )
        )
