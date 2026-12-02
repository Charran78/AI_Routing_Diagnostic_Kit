from django.core.validators import MaxValueValidator, MinValueValidator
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


class RoutingPolicy(models.Model):
    confidence_threshold = models.PositiveSmallIntegerField(
        "umbral de confianza (%)",
        default=65,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    require_human_on_pii = models.BooleanField(
        "exigir revisión humana ante cualquier PII",
        default=False,
    )
    require_human_on_medium_security = models.BooleanField(
        "escalar riesgo de seguridad medio a revisión humana",
        default=True,
    )

    class Meta:
        verbose_name = "política de decisión"
        verbose_name_plural = "políticas de decisión"

    @classmethod
    def get_solo(cls) -> "RoutingPolicy":
        policy, _ = cls.objects.get_or_create(pk=1)
        return policy

    def __str__(self) -> str:
        return f"Política local (umbral {self.confidence_threshold}%)"


class AppendOnlyQuerySet(models.QuerySet):
    def update(self, **kwargs: object) -> int:
        raise TypeError("El ledger de auditoría es append-only.")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise TypeError("El ledger de auditoría es append-only.")

    def bulk_update(
        self,
        objs: object,
        fields: object,
        batch_size: int | None = None,
    ) -> int:
        raise TypeError("El ledger de auditoría es append-only.")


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
