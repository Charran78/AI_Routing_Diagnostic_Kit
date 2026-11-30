from django.db import models

from enterprise.services import AuditEntry


class Department(models.Model):
    name = models.CharField("nombre", max_length=100, unique=True)
    slug = models.SlugField("identificador", max_length=100, unique=True)
    description = models.CharField("descripción", max_length=240, blank=True)
    active = models.BooleanField("activo", default=True)

    class Meta:
        ordering = ("name",)
        verbose_name = "departamento"
        verbose_name_plural = "departamentos"

    def __str__(self) -> str:
        return self.name


class RoutingQueue(models.Model):
    name = models.CharField("nombre", max_length=100)
    slug = models.SlugField("identificador", max_length=100, unique=True)
    department = models.ForeignKey(
        Department,
        verbose_name="departamento",
        on_delete=models.PROTECT,
        related_name="queues",
    )
    email_destination = models.EmailField("destino de correo", blank=True)
    active = models.BooleanField("activa", default=True)

    class Meta:
        ordering = ("department__name", "name")
        verbose_name = "cola"
        verbose_name_plural = "colas"

    def __str__(self) -> str:
        return self.name


class RoutingRule(models.Model):
    class MatchField(models.TextChoices):
        SUBJECT = "subject", "Asunto"
        SENDER = "sender", "Remitente"
        BODY = "body", "Contenido (se evalúa sin guardar)"
        SUBJECT_BODY = "subject_body", "Asunto + contenido"

    name = models.CharField("nombre", max_length=100)
    match_field = models.CharField(
        "campo",
        max_length=12,
        choices=MatchField.choices,
        default=MatchField.SUBJECT,
    )
    match_value = models.CharField("contiene", max_length=100)
    queue = models.ForeignKey(
        RoutingQueue,
        verbose_name="cola de destino",
        on_delete=models.PROTECT,
        related_name="rules",
    )
    priority = models.PositiveIntegerField("prioridad (menor primero)", default=100)
    active = models.BooleanField("activa", default=True)

    class Meta:
        ordering = ("priority", "id")
        verbose_name = "regla"
        verbose_name_plural = "reglas"

    def __str__(self) -> str:
        return self.name


class CustomerInstallation(models.Model):
    customer_name = models.CharField("cliente", max_length=160)
    name = models.CharField("instalación", max_length=160)
    location = models.CharField("ubicación", max_length=240, blank=True)
    created_at = models.DateTimeField("registrada", auto_now_add=True)

    class Meta:
        ordering = ("customer_name", "name")
        verbose_name = "instalación de cliente"
        verbose_name_plural = "instalaciones de clientes"

    def __str__(self) -> str:
        return f"{self.customer_name} — {self.name}"


class Asset(models.Model):
    class Status(models.TextChoices):
        IN_SERVICE = "in_service", "En servicio"
        UNDER_REPAIR = "under_repair", "En reparación"
        REPLACED = "replaced", "Sustituido"
        RETIRED = "retired", "Retirado"

    installation = models.ForeignKey(
        CustomerInstallation,
        verbose_name="instalación",
        on_delete=models.PROTECT,
        related_name="assets",
    )
    asset_tag = models.CharField("identificador", max_length=100, unique=True)
    name = models.CharField("activo", max_length=160)
    manufacturer_model = models.CharField("fabricante/modelo", max_length=160, blank=True)
    serial_number = models.CharField("número de serie", max_length=160, blank=True)
    status = models.CharField(
        "estado",
        max_length=20,
        choices=Status.choices,
        default=Status.IN_SERVICE,
    )
    created_at = models.DateTimeField("registrado", auto_now_add=True)

    class Meta:
        ordering = ("asset_tag",)
        verbose_name = "activo"
        verbose_name_plural = "activos"

    def __str__(self) -> str:
        return f"{self.asset_tag} — {self.name}"


class SupportCase(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Abierta"
        IN_PROGRESS = "in_progress", "En curso"
        RESOLVED = "resolved", "Resuelta"
        CLOSED = "closed", "Cerrada"

    class Priority(models.TextChoices):
        LOW = "low", "Baja"
        MEDIUM = "medium", "Media"
        HIGH = "high", "Alta"
        CRITICAL = "critical", "Crítica"

    installation = models.ForeignKey(
        CustomerInstallation,
        verbose_name="instalación",
        on_delete=models.PROTECT,
        related_name="cases",
    )
    asset = models.ForeignKey(
        Asset,
        verbose_name="activo afectado",
        on_delete=models.PROTECT,
        related_name="cases",
        null=True,
        blank=True,
    )
    reporter_name = models.CharField("nombre declarado por quien informa", max_length=160)
    reporter_email = models.EmailField("correo declarado por quien informa")
    affected_name = models.CharField("nombre de la persona afectada", max_length=160)
    affected_email = models.EmailField("correo de la persona afectada")
    summary = models.CharField("asunto / resumen operativo", max_length=240)
    description = models.TextField("descripción redactada", max_length=8000)
    occurred_at = models.DateTimeField(
        "hora declarada del incidente",
        null=True,
        blank=True,
    )
    received_at = models.DateTimeField("recibida", auto_now_add=True, db_index=True)
    status = models.CharField(
        "estado",
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
    )
    priority = models.CharField(
        "prioridad",
        max_length=20,
        choices=Priority.choices,
        default=Priority.MEDIUM,
    )
    queue = models.ForeignKey(
        RoutingQueue,
        verbose_name="cola",
        on_delete=models.PROTECT,
        related_name="support_cases",
    )
    created_by = models.CharField("operador interno", max_length=150)

    class Meta:
        ordering = ("-received_at", "-pk")
        verbose_name = "incidencia"
        verbose_name_plural = "incidencias"
        permissions = [
            ("view_support_data", "Puede consultar expedientes y activos"),
            ("manage_support_data", "Puede gestionar expedientes y activos"),
        ]

    def __str__(self) -> str:
        return f"INC-{self.pk}: {self.summary}"

    def clean(self) -> None:
        super().clean()
        if self.asset_id and self.installation_id and (
            self.asset.installation_id != self.installation_id
        ):
            from django.core.exceptions import ValidationError

            raise ValidationError(
                {"asset": "El activo debe pertenecer a la instalación seleccionada."}
            )


class AppendOnlyQuerySet(models.QuerySet):
    def update(self, **kwargs: object) -> int:
        raise TypeError("El historial es append-only.")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise TypeError("El historial es append-only.")

    def bulk_update(
        self,
        objs: object,
        fields: object,
        batch_size: int | None = None,
    ) -> int:
        raise TypeError("El historial es append-only.")


class AppendOnlyModel(models.Model):
    created_at = models.DateTimeField("fecha UTC", auto_now_add=True)
    actor = models.CharField("actor interno", max_length=150, editable=False)

    class Meta:
        abstract = True

    def save(self, *args: object, **kwargs: object) -> None:
        if not self._state.adding:
            raise TypeError("El historial es append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args: object, **kwargs: object) -> tuple[int, dict[str, int]]:
        raise TypeError("El historial es append-only.")


class CaseTimelineEvent(AppendOnlyModel):
    class EventType(models.TextChoices):
        OPENED = "opened", "Incidencia abierta"
        UPDATED = "updated", "Incidencia actualizada"
        ASSET_INTERVENTION = "asset_intervention", "Intervención de activo"
        ASSET_REPLACED = "asset_replaced", "Activo sustituido"

    case = models.ForeignKey(
        SupportCase,
        verbose_name="incidencia",
        on_delete=models.PROTECT,
        related_name="timeline",
    )
    event_type = models.CharField(
        "tipo de evento",
        max_length=40,
        choices=EventType.choices,
    )
    note = models.TextField("nota operativa", max_length=2000, blank=True)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ("created_at", "pk")
        verbose_name = "evento de incidencia"
        verbose_name_plural = "eventos de incidencia"


class AssetTimelineEvent(AppendOnlyModel):
    class EventType(models.TextChoices):
        REGISTERED = "registered", "Activo registrado"
        INTERVENTION = "intervention", "Intervención"
        INCIDENT_REFERENCE = "incident_reference", "Referencia de incidencia"
        REPLACED = "replaced", "Activo sustituido"
        REPLACEMENT_RECEIVED = "replacement_received", "Activo sustituto registrado"

    asset = models.ForeignKey(
        Asset,
        verbose_name="activo",
        on_delete=models.PROTECT,
        related_name="timeline",
    )
    case = models.ForeignKey(
        SupportCase,
        verbose_name="incidencia",
        on_delete=models.PROTECT,
        related_name="asset_events",
        null=True,
        blank=True,
    )
    related_asset = models.ForeignKey(
        Asset,
        verbose_name="activo relacionado",
        on_delete=models.PROTECT,
        related_name="related_timeline_events",
        null=True,
        blank=True,
    )
    event_type = models.CharField("tipo de evento", max_length=40, choices=EventType.choices)
    note = models.TextField("nota operativa", max_length=2000, blank=True)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ("created_at", "pk")
        verbose_name = "evento de activo"
        verbose_name_plural = "eventos de activo"


class AssetReplacement(AppendOnlyModel):
    old_asset = models.ForeignKey(
        Asset,
        verbose_name="activo sustituido",
        on_delete=models.PROTECT,
        related_name="replacements_as_old",
    )
    new_asset = models.ForeignKey(
        Asset,
        verbose_name="activo sustituto",
        on_delete=models.PROTECT,
        related_name="replacements_as_new",
    )
    case = models.ForeignKey(
        SupportCase,
        verbose_name="incidencia asociada",
        on_delete=models.PROTECT,
        related_name="asset_replacements",
    )

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ("created_at", "pk")
        verbose_name = "sustitución de activo"
        verbose_name_plural = "sustituciones de activos"


class AuditEvent(models.Model):
    actor = models.CharField("actor", max_length=150)
    created_at = models.DateTimeField("fecha", auto_now_add=True, db_index=True)
    action = models.CharField("acción", max_length=40)
    object_type = models.CharField("tipo de objeto", max_length=40)
    object_id = models.CharField("identificador de objeto", max_length=80)
    snapshot = models.JSONField("snapshot redactado", default=dict)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "evento de auditoría"
        verbose_name_plural = "eventos de auditoría"
        permissions = [
            ("manage_secret_vault", "Puede gestionar credenciales de la bóveda segura"),
        ]

    def save(self, *args: object, **kwargs: object) -> None:
        if not self._state.adding:
            raise TypeError("El ledger de auditoría es append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args: object, **kwargs: object) -> tuple[int, dict[str, int]]:
        raise TypeError("El ledger de auditoría es append-only.")


class DjangoAuditRepository:
    """Adaptador ORM del puerto de auditoría definido en la capa de servicio."""

    def append(self, entry: AuditEntry) -> None:
        AuditEvent.objects.create(
            actor=entry.actor,
            action=entry.action,
            object_type=entry.object_type,
            object_id=entry.object_id,
            snapshot=entry.snapshot,
        )
