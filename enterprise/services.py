from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import hmac
import json
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from enterprise.models import Asset, AssetReplacement, RoutingQueue, SupportCase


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


def _record_support_audit(
    *,
    actor: str,
    action: str,
    object_type: str,
    object_id: str,
) -> None:
    from enterprise.models import DjangoAuditRepository

    record_audit(
        DjangoAuditRepository(),
        actor=actor,
        action=action,
        object_type=object_type,
        object_id=object_id,
    )


def register_asset(*, asset: Asset, actor: str) -> Asset:
    from django.db import transaction

    from enterprise.models import Asset, AssetTimelineEvent

    if not isinstance(asset, Asset) or asset.pk is not None:
        raise TypeError("Se requiere un activo nuevo.")
    with transaction.atomic():
        asset.full_clean()
        asset.save()
        AssetTimelineEvent.objects.create(
            asset=asset,
            actor=actor[:150],
            event_type=AssetTimelineEvent.EventType.REGISTERED,
            note=(
                "Activo registrado en la instalación con estado "
                f"{asset.get_status_display()}."
            ),
        )
        _record_support_audit(
            actor=actor,
            action="registrar",
            object_type="activo",
            object_id=str(asset.pk),
        )
    return asset


def open_support_case(*, case: SupportCase, actor: str) -> SupportCase:
    from django.db import transaction

    from enterprise.models import (
        AssetTimelineEvent,
        CaseTimelineEvent,
        SupportCase,
    )
    from enterprise.privacy import redact_sensitive_text

    if not isinstance(case, SupportCase) or case.pk is not None:
        raise TypeError("Se requiere una incidencia nueva.")
    with transaction.atomic():
        case.created_by = actor[:150]
        case.summary = redact_sensitive_text(case.summary)
        case.description = redact_sensitive_text(case.description)
        case.full_clean()
        case.save()
        CaseTimelineEvent.objects.create(
            case=case,
            actor=actor[:150],
            event_type=CaseTimelineEvent.EventType.OPENED,
            note="Incidencia abierta.",
        )
        if case.asset_id:
            AssetTimelineEvent.objects.create(
                asset_id=case.asset_id,
                case=case,
                actor=actor[:150],
                event_type=AssetTimelineEvent.EventType.INCIDENT_REFERENCE,
                note=f"Incidencia asociada: INC-{case.pk}.",
            )
        _record_support_audit(
            actor=actor,
            action="abrir",
            object_type="incidencia",
            object_id=str(case.pk),
        )
    return case


def update_support_case(
    *,
    case_id: int,
    status: str,
    priority: str,
    queue: RoutingQueue,
    note: str,
    actor: str,
) -> SupportCase:
    from django.db import transaction

    from enterprise.models import CaseTimelineEvent, RoutingQueue, SupportCase
    from enterprise.privacy import redact_sensitive_text

    if not isinstance(queue, RoutingQueue):
        raise TypeError("Se requiere una cola válida.")
    with transaction.atomic():
        case = SupportCase.objects.select_for_update().select_related("queue").get(
            pk=case_id
        )
        change_notes: list[str] = []
        if case.status != status:
            change_notes.append(
                "Estado cambiado: "
                f"{case.get_status_display()} → "
                f"{dict(SupportCase.Status.choices).get(status, status)}."
            )
        if case.priority != priority:
            change_notes.append(
                "Prioridad cambiada: "
                f"{case.get_priority_display()} → "
                f"{dict(SupportCase.Priority.choices).get(priority, priority)}."
            )
        if case.queue_id != queue.pk:
            change_notes.append(
                f"Cola cambiada: {case.queue.name} → {queue.name}."
            )
        case.status = status
        case.priority = priority
        case.queue = queue
        case.full_clean()
        case.save(update_fields=("status", "priority", "queue"))
        safe_note = redact_sensitive_text(note)
        if change_notes or safe_note.strip():
            CaseTimelineEvent.objects.create(
                case=case,
                actor=actor[:150],
                event_type=CaseTimelineEvent.EventType.UPDATED,
                note=" ".join((*change_notes, safe_note)).strip(),
            )
            _record_support_audit(
                actor=actor,
                action="actualizar",
                object_type="incidencia",
                object_id=str(case.pk),
            )
    return case


def record_asset_intervention(
    *,
    asset_id: int,
    case_id: int | None,
    status: str,
    note: str,
    actor: str,
) -> Asset:
    from django.db import transaction

    from enterprise.models import (
        Asset,
        AssetTimelineEvent,
        CaseTimelineEvent,
        SupportCase,
    )
    from enterprise.privacy import redact_sensitive_text

    with transaction.atomic():
        asset = Asset.objects.select_for_update().get(pk=asset_id)
        case = (
            SupportCase.objects.select_for_update().get(pk=case_id)
            if case_id is not None
            else None
        )
        if case and (
            case.asset_id != asset.pk
            or case.installation_id != asset.installation_id
        ):
            raise ValueError("La incidencia no está asociada a este activo.")
        if asset.status == Asset.Status.REPLACED:
            raise ValueError("No se puede intervenir un activo sustituido.")
        if status and status not in {
            Asset.Status.IN_SERVICE,
            Asset.Status.UNDER_REPAIR,
            Asset.Status.RETIRED,
        }:
            raise ValueError("El estado indicado no es válido para una intervención.")

        status_note = ""
        if status and asset.status != status:
            status_note = (
                f"Estado cambiado: {asset.get_status_display()} → "
                f"{dict(Asset.Status.choices).get(status, status)}. "
            )
            asset.status = status
            asset.save(update_fields=("status",))
        safe_note = redact_sensitive_text(note)
        AssetTimelineEvent.objects.create(
            asset=asset,
            case=case,
            actor=actor[:150],
            event_type=AssetTimelineEvent.EventType.INTERVENTION,
            note=f"{status_note}{safe_note}".strip(),
        )
        if case:
            CaseTimelineEvent.objects.create(
                case=case,
                actor=actor[:150],
                event_type=CaseTimelineEvent.EventType.ASSET_INTERVENTION,
                note=f"Intervención registrada para el activo {asset.asset_tag}.",
            )
        _record_support_audit(
            actor=actor,
            action="intervención",
            object_type="activo",
            object_id=str(asset.pk),
        )
    return asset


def replace_asset(
    *,
    old_asset_id: int,
    case_id: int,
    asset_tag: str,
    name: str,
    manufacturer_model: str,
    serial_number: str,
    note: str,
    actor: str,
) -> AssetReplacement:
    from django.db import transaction

    from enterprise.models import (
        Asset,
        AssetReplacement,
        AssetTimelineEvent,
        CaseTimelineEvent,
        SupportCase,
    )
    from enterprise.privacy import redact_sensitive_text

    with transaction.atomic():
        old_asset = Asset.objects.select_for_update().get(pk=old_asset_id)
        case = SupportCase.objects.select_for_update().get(pk=case_id)
        if (
            case.asset_id != old_asset.pk
            or case.installation_id != old_asset.installation_id
        ):
            raise ValueError("La incidencia no está asociada al activo sustituido.")
        if old_asset.status in {Asset.Status.REPLACED, Asset.Status.RETIRED}:
            raise ValueError("El activo ya no puede sustituirse.")

        new_asset = Asset(
            installation=old_asset.installation,
            asset_tag=asset_tag,
            name=name,
            manufacturer_model=manufacturer_model,
            serial_number=serial_number,
            status=Asset.Status.IN_SERVICE,
        )
        new_asset.full_clean()
        new_asset.save()
        old_asset.status = Asset.Status.REPLACED
        old_asset.save(update_fields=("status",))
        replacement = AssetReplacement.objects.create(
            actor=actor[:150],
            old_asset=old_asset,
            new_asset=new_asset,
            case=case,
        )
        reference = f" en INC-{case.pk}."
        AssetTimelineEvent.objects.create(
            asset=old_asset,
            case=case,
            related_asset=new_asset,
            actor=actor[:150],
            event_type=AssetTimelineEvent.EventType.REPLACED,
            note=f"Sustituido por {new_asset.asset_tag}{reference}",
        )
        AssetTimelineEvent.objects.create(
            asset=new_asset,
            case=case,
            related_asset=old_asset,
            actor=actor[:150],
            event_type=AssetTimelineEvent.EventType.REPLACEMENT_RECEIVED,
            note=f"Sustituye a {old_asset.asset_tag}{reference}",
        )
        safe_note = redact_sensitive_text(note)
        if safe_note.strip():
            CaseTimelineEvent.objects.create(
                case=case,
                actor=actor[:150],
                event_type=CaseTimelineEvent.EventType.ASSET_REPLACED,
                note=(
                    f"Activo {old_asset.asset_tag} sustituido por "
                    f"{new_asset.asset_tag}. {safe_note}"
                ),
            )
        else:
            CaseTimelineEvent.objects.create(
                case=case,
                actor=actor[:150],
                event_type=CaseTimelineEvent.EventType.ASSET_REPLACED,
                note=(
                    f"Activo {old_asset.asset_tag} sustituido por "
                    f"{new_asset.asset_tag}."
                ),
            )
        _record_support_audit(
            actor=actor,
            action="sustituir",
            object_type="sustitucion",
            object_id=str(replacement.pk),
        )
    return replacement
