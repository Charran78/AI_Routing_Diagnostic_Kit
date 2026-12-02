from dataclasses import dataclass
from hashlib import sha256
import hmac
import json
from typing import Protocol


AuditValue = str | int | bool | None


@dataclass(frozen=True)
class AuditEntry:
    actor: str
    action: str
    object_type: str
    object_id: str
    snapshot: dict[str, AuditValue]


class AuditRepository(Protocol):
    def append(self, entry: AuditEntry) -> None: ...


SAFE_SNAPSHOT_FIELDS = {
    "queue_id",
    "rule_id",
    "destination_configured",
    "matched",
    "case_count",
    "configuration_fingerprint",
    "secret_service",
    "configured",
    "channel",
    "route_outcome",
    "contains_pii",
    "security_risk",
    "service_outage",
    "human_review_required",
    "cloud_blocked",
    "confidence_threshold",
    "require_human_on_pii",
    "require_human_on_medium_security",
}


def configuration_fingerprint(
    configuration: dict[str, AuditValue],
    key: str,
) -> str:
    """Creates a keyed version marker without persisting configuration values."""
    canonical = json.dumps(
        configuration,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hmac.new(
        key.encode("utf-8"),
        canonical.encode("utf-8"),
        sha256,
    ).hexdigest()


def record_audit(
    repository: AuditRepository,
    *,
    actor: str,
    action: str,
    object_type: str,
    object_id: str,
    snapshot: dict[str, AuditValue] | None = None,
) -> None:
    """Añade metadatos permitidos; no acepta contenido, correo ni credenciales."""
    safe_snapshot = {
        key: value
        for key, value in (snapshot or {}).items()
        if key in SAFE_SNAPSHOT_FIELDS and isinstance(value, (str, int, bool))
    }
    repository.append(
        AuditEntry(
            actor=actor[:150],
            action=action[:40],
            object_type=object_type[:40],
            object_id=object_id[:80],
            snapshot=safe_snapshot,
        )
    )
