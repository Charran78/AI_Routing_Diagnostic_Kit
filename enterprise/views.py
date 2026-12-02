from typing import Protocol, cast
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.debug import sensitive_variables
from django.views.generic import (
    CreateView,
    FormView,
    ListView,
    TemplateView,
    UpdateView,
)

from enterprise.adapters import KeyringSecretVault, OllamaLocalClassifier
from enterprise.domain import (
    Channel,
    GatekeeperDecision,
    MatchField,
    QueueSpec,
    RoutingRequest,
    RuleSpec,
    evaluate_gatekeeper,
)
from enterprise.forms import (
    DecisionForm,
    DepartmentForm,
    GoldenSetUploadForm,
    PolicyForm,
    QueueForm,
    RuleForm,
    SecretDeleteForm,
    SecretReferenceForm,
    SecretWriteForm,
)
from enterprise.models import (
    AuditEvent,
    Department,
    DjangoAuditRepository,
    RoutingPolicy,
    RoutingQueue,
    RoutingRule,
)
from enterprise.services import configuration_fingerprint, record_audit
from enterprise.vault import SecretVaultError, SecretVaultService, VaultUnavailableError


def _configuration_values(instance: object) -> dict[str, str | int | bool | None]:
    if isinstance(instance, Department):
        return {
            "name": instance.name,
            "slug": instance.slug,
            "description": instance.description,
            "active": instance.active,
        }
    if isinstance(instance, RoutingQueue):
        return {
            "name": instance.name,
            "slug": instance.slug,
            "department_id": instance.department_id,
            "email_destination": instance.email_destination,
            "active": instance.active,
        }
    if isinstance(instance, RoutingRule):
        return {
            "name": instance.name,
            "match_field": instance.match_field,
            "match_value": instance.match_value,
            "queue_id": instance.queue_id,
            "priority": instance.priority,
            "active": instance.active,
        }
    if isinstance(instance, RoutingPolicy):
        return {
            "confidence_threshold": instance.confidence_threshold,
            "require_human_on_pii": instance.require_human_on_pii,
            "require_human_on_medium_security": instance.require_human_on_medium_security,
        }
    raise TypeError(f"Unsupported auditable configuration: {type(instance).__name__}")


class _Actor(Protocol):
    pk: object


def _audit_actor(user: _Actor) -> str:
    return f"user:{user.pk}"


class HomeView(LoginRequiredMixin, TemplateView):
    template_name = "enterprise/home.html"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "department_count": Department.objects.count(),
                "queue_count": RoutingQueue.objects.count(),
                "rule_count": RoutingRule.objects.count(),
                "audit_count": AuditEvent.objects.count(),
                "policy": RoutingPolicy.get_solo(),
            }
        )
        return context


class AuditCreateView(LoginRequiredMixin, CreateView):
    template_name = "enterprise/object_form.html"
    success_url = reverse_lazy("inicio")
    audit_action = "crear"
    audit_object_type = ""
    page_title = ""

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.page_title
        context["cancel_url"] = self.success_url
        return context

    def form_valid(self, form: object) -> HttpResponse:
        with transaction.atomic():
            response = super().form_valid(form)
            record_audit(
                DjangoAuditRepository(),
                actor=_audit_actor(self.request.user),
                action=self.audit_action,
                object_type=self.audit_object_type,
                object_id=str(self.object.pk),
                snapshot={
                    "configuration_fingerprint": configuration_fingerprint(
                        _configuration_values(self.object),
                        settings.SECRET_KEY,
                    )
                },
            )
        messages.success(self.request, "Cambios guardados.")
        return response


class AuditUpdateView(LoginRequiredMixin, UpdateView):
    template_name = "enterprise/object_form.html"
    success_url = reverse_lazy("inicio")
    audit_action = "actualizar"
    audit_object_type = ""
    page_title = ""

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.page_title
        context["cancel_url"] = self.success_url
        return context

    def form_valid(self, form: object) -> HttpResponse:
        with transaction.atomic():
            response = super().form_valid(form)
            record_audit(
                DjangoAuditRepository(),
                actor=_audit_actor(self.request.user),
                action=self.audit_action,
                object_type=self.audit_object_type,
                object_id=str(self.object.pk),
                snapshot={
                    "configuration_fingerprint": configuration_fingerprint(
                        _configuration_values(self.object),
                        settings.SECRET_KEY,
                    )
                },
            )
        messages.success(self.request, "Cambios guardados.")
        return response


class DepartmentListView(LoginRequiredMixin, ListView):
    model = Department
    template_name = "enterprise/departments.html"
    context_object_name = "departments"


class DepartmentCreateView(AuditCreateView):
    model = Department
    form_class = DepartmentForm
    audit_object_type = "departamento"
    page_title = "Añadir departamento"
    success_url = reverse_lazy("departamentos")


class DepartmentUpdateView(AuditUpdateView):
    model = Department
    form_class = DepartmentForm
    audit_object_type = "departamento"
    page_title = "Editar departamento"
    success_url = reverse_lazy("departamentos")


class QueueListView(LoginRequiredMixin, ListView):
    model = RoutingQueue
    template_name = "enterprise/queues.html"
    context_object_name = "queues"
    queryset = RoutingQueue.objects.select_related("department")


class QueueCreateView(AuditCreateView):
    model = RoutingQueue
    form_class = QueueForm
    audit_object_type = "cola"
    page_title = "Añadir cola"
    success_url = reverse_lazy("colas")


class QueueUpdateView(AuditUpdateView):
    model = RoutingQueue
    form_class = QueueForm
    audit_object_type = "cola"
    page_title = "Editar cola"
    success_url = reverse_lazy("colas")


class RuleListView(LoginRequiredMixin, ListView):
    model = RoutingRule
    template_name = "enterprise/rules.html"
    context_object_name = "rules"
    queryset = RoutingRule.objects.select_related("queue", "queue__department")


class RuleCreateView(AuditCreateView):
    model = RoutingRule
    form_class = RuleForm
    audit_object_type = "regla"
    page_title = "Añadir regla"
    success_url = reverse_lazy("reglas")


class RuleUpdateView(AuditUpdateView):
    model = RoutingRule
    form_class = RuleForm
    audit_object_type = "regla"
    page_title = "Editar regla"
    success_url = reverse_lazy("reglas")


_ROUTE_LABELS: dict[str, str] = {
    "regla_local": "Regla determinista local (0 tokens)",
    "slm_local": "SLM local (Ollama)",
    "revision_humana": "Revisión humana obligatoria",
    "cloud_necesario": "Cloud necesario (detenido en el límite local)",
}

_REASON_LABELS: dict[str, str] = {
    "regla_determinista": "Coincidencia exacta con regla activa configurada",
    "slm_local": "Clasificado por SLM local con confianza suficiente",
    "pii_detectada_bloqueo_cloud": "Datos personales (PII) detectados: salida a cloud bloqueada",
    "pii_requiere_revision_humana": "Política activa: la presencia de PII exige revisión humana",
    "corte_servicio_detectado": "Corte total de servicio detectado por palabras clave",
    "corte_servicio_slm": "Corte total de servicio indicado por el SLM",
    "negacion_corte_servicio": "Negación explícita de corte total respetada por guardrail",
    "autenticacion_fallida": "Fallo de autenticación SPF/DMARC",
    "enlace_ip": "Enlace sospechoso a dirección IP directa",
    "discrepancia_reply_to": "Dominio de Reply-To distinto al del remitente",
    "riesgo_seguridad_elevado": "Riesgo de seguridad medio o alto",
    "baja_confianza_detenido_en_local": "Confianza por debajo del umbral: detenido en local para revisión humana",
    "baja_confianza_con_restriccion_local": "Confianza baja con PII/riesgo: escalado directo a revisión humana",
    "slm_local_no_disponible": "SLM local no disponible (fallo seguro a revisión humana)",
    "slm_respuesta_invalida": "Respuesta inválida del SLM local (fallo seguro a revisión humana)",
    "cola_slm_desconocida": "La cola propuesta por el SLM no está activa",
    "sin_regla_coincidente": "Ninguna regla coincidió y el SLM local no se ejecutó",
}


class PolicyUpdateView(LoginRequiredMixin, UpdateView):
    model = RoutingPolicy
    form_class = PolicyForm
    template_name = "enterprise/policy.html"
    success_url = reverse_lazy("politica")

    def get_object(self, queryset: object = None) -> RoutingPolicy:
        return RoutingPolicy.get_solo()

    def form_valid(self, form: PolicyForm) -> HttpResponse:
        with transaction.atomic():
            response = super().form_valid(form)
            record_audit(
                DjangoAuditRepository(),
                actor=_audit_actor(self.request.user),
                action="actualizar",
                object_type="politica",
                object_id=str(self.object.pk),
                snapshot={
                    "confidence_threshold": self.object.confidence_threshold,
                    "require_human_on_pii": self.object.require_human_on_pii,
                    "require_human_on_medium_security": (
                        self.object.require_human_on_medium_security
                    ),
                    "configuration_fingerprint": configuration_fingerprint(
                        _configuration_values(self.object),
                        settings.SECRET_KEY,
                    ),
                },
            )
        messages.success(self.request, "Política de decisión guardada.")
        return response


@method_decorator(sensitive_post_parameters(), name="dispatch")
@method_decorator(sensitive_variables(), name="form_valid")
class DecisionView(LoginRequiredMixin, FormView):
    template_name = "enterprise/decision.html"
    form_class = DecisionForm

    def _build_slm_classifier(self, use_slm: bool) -> OllamaLocalClassifier | None:
        return OllamaLocalClassifier() if use_slm else None

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context.setdefault("policy", RoutingPolicy.get_solo())
        return context

    def form_valid(self, form: DecisionForm) -> HttpResponse:
        policy = RoutingPolicy.get_solo()
        queues = list(
            RoutingQueue.objects.filter(active=True).select_related("department")
        )
        rules = list(RoutingRule.objects.filter(active=True).select_related("queue"))
        channel = cast(Channel, form.cleaned_data["channel"])
        auth_status = form.cleaned_data["auth_status"]
        use_slm = bool(form.cleaned_data.get("use_slm"))
        decision: GatekeeperDecision = evaluate_gatekeeper(
            RoutingRequest(
                subject=form.cleaned_data["subject"],
                sender=form.cleaned_data["sender"],
                body=form.cleaned_data["body"],
                channel=channel,
                reply_to=form.cleaned_data["reply_to"],
                spf=auth_status,
                dmarc=auth_status,
            ),
            [
                RuleSpec(
                    id=rule.pk,
                    name=rule.name,
                    match_field=cast(MatchField, rule.match_field),
                    match_value=rule.match_value,
                    queue_id=rule.queue_id,
                    priority=rule.priority,
                    active=rule.active,
                )
                for rule in rules
            ],
            [
                QueueSpec(
                    id=queue.pk,
                    name=queue.name,
                    active=queue.active,
                    destination_configured=bool(queue.email_destination),
                    slug=queue.slug,
                )
                for queue in queues
            ],
            slm_classifier=self._build_slm_classifier(use_slm),
            confidence_threshold=policy.confidence_threshold,
            require_human_on_pii=policy.require_human_on_pii,
            require_human_on_medium_security=policy.require_human_on_medium_security,
        )
        target = next(
            (queue for queue in queues if queue.pk == decision.queue_id),
            None,
        )
        decision_configuration: dict[str, str | int | bool | None] = {
            f"policy_{key}": value
            for key, value in _configuration_values(policy).items()
        }
        for rule in rules:
            decision_configuration.update(
                {
                    f"rule_{rule.pk}_{key}": value
                    for key, value in _configuration_values(rule).items()
                }
            )
        for queue in queues:
            decision_configuration.update(
                {
                    f"queue_{queue.pk}_{key}": value
                    for key, value in _configuration_values(queue).items()
                }
            )
        record_audit(
            DjangoAuditRepository(),
            actor=_audit_actor(self.request.user),
            action="decisión",
            object_type="simulación",
            object_id=str(uuid4()),
            snapshot={
                "matched": decision.rule_id is not None,
                "queue_id": decision.queue_id,
                "rule_id": decision.rule_id,
                "destination_configured": decision.destination_configured,
                "channel": channel,
                "route_outcome": decision.route_outcome,
                "contains_pii": decision.contains_pii,
                "security_risk": decision.security_risk,
                "service_outage": decision.service_outage,
                "human_review_required": decision.human_review_required,
                "cloud_blocked": decision.cloud_blocked,
                "confidence_threshold": policy.confidence_threshold,
                "configuration_fingerprint": configuration_fingerprint(
                    decision_configuration,
                    settings.SECRET_KEY,
                ),
            },
        )
        reason_descriptions = [
            _REASON_LABELS.get(reason, reason) for reason in decision.reasons
        ]
        return self.render_to_response(
            self.get_context_data(
                form=form,
                decision=decision,
                target=target,
                policy=policy,
                route_label=_ROUTE_LABELS.get(
                    decision.route_outcome, decision.route_outcome
                ),
                reason_descriptions=reason_descriptions,
            )
        )


class GoldenSetView(LoginRequiredMixin, FormView):
    template_name = "enterprise/golden_set.html"
    form_class = GoldenSetUploadForm

    def form_invalid(self, form: GoldenSetUploadForm) -> HttpResponse:
        if getattr(self.request, "golden_set_upload_too_large", False):
            form.add_error(None, "El fichero no puede superar 2 MiB.")
        return super().form_invalid(form)

    def form_valid(self, form: GoldenSetUploadForm) -> HttpResponse:
        if getattr(self.request, "golden_set_upload_too_large", False):
            form.add_error(None, "El fichero no puede superar 2 MiB.")
            return self.form_invalid(form)
        validation = form.cleaned_data["validation"]
        record_audit(
            DjangoAuditRepository(),
            actor=_audit_actor(self.request.user),
            action="validar",
            object_type="golden_set",
            object_id=str(uuid4()),
            snapshot={"case_count": validation.case_count},
        )
        return self.render_to_response(
            self.get_context_data(form=form, validation=validation)
        )


class AuditListView(LoginRequiredMixin, ListView):
    template_name = "enterprise/audit.html"
    context_object_name = "events"
    queryset = AuditEvent.objects.all()
    paginate_by = 50


def get_secret_vault() -> SecretVaultService:
    return SecretVaultService(KeyringSecretVault())


@method_decorator(never_cache, name="dispatch")
@method_decorator(sensitive_post_parameters(), name="dispatch")
@method_decorator(sensitive_variables(), name="post")
class SecretVaultView(LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    template_name = "enterprise/vault.html"
    permission_required = "enterprise.manage_secret_vault"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context.setdefault("reference_form", SecretReferenceForm())
        context.setdefault("write_form", SecretWriteForm())
        context.setdefault("delete_form", SecretDeleteForm())
        return context

    def post(
        self,
        request: HttpRequest,
        *args: object,
        **kwargs: object,
    ) -> HttpResponse:
        action = request.POST.get("action")
        forms_by_action = {
            "check": ("reference_form", SecretReferenceForm),
            "save": ("write_form", SecretWriteForm),
            "delete": ("delete_form", SecretDeleteForm),
        }
        form_config = forms_by_action.get(action or "")
        if form_config is None:
            return HttpResponseBadRequest("Acción no válida.")

        context_key, form_class = form_config
        form = form_class(request.POST)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(**{context_key: form}))

        service = form.cleaned_data["service"]
        alias = form.cleaned_data["alias"]
        operation_id = str(uuid4())
        actor = _audit_actor(request.user)
        reference_fingerprint = configuration_fingerprint(
            {"service": service, "alias": alias},
            settings.SECRET_KEY,
        )

        def audit_operation(action_name: str, configured: bool | None = None) -> None:
            snapshot: dict[str, str | bool] = {
                "secret_service": service,
                "configuration_fingerprint": reference_fingerprint,
            }
            if configured is not None:
                snapshot["configured"] = configured
            record_audit(
                DjangoAuditRepository(),
                actor=actor,
                action=action_name,
                object_type="boveda",
                object_id=operation_id,
                snapshot=snapshot,
            )

        operation_names = {
            "check": ("consulta_iniciada", "consulta_completada", "consulta_fallida"),
            "save": ("guardado_iniciado", "guardado_completado", "guardado_fallido"),
            "delete": ("borrado_iniciado", "borrado_completado", "borrado_fallido"),
        }
        start_action, success_action, failure_action = operation_names[action]
        audit_operation(start_action)
        vault = get_secret_vault()
        try:
            if action == "check":
                configured = vault.is_configured(service, alias)
                result = "configurada" if configured else "no configurada"
                messages.info(request, f"Credencial {result}.")
                audit_operation(success_action, configured)
            elif action == "save":
                vault.set_secret(service, alias, form.cleaned_data["secret"])
                audit_operation(success_action, True)
                messages.success(
                    request,
                    "Credencial guardada en el almacén del sistema. "
                    "No se volverá a mostrar.",
                )
            else:
                removed = vault.delete_secret(service, alias)
                audit_operation(success_action, not removed)
                result = "eliminada" if removed else "ya no estaba configurada"
                messages.success(request, f"Credencial {result}.")
        except VaultUnavailableError:
            audit_operation(failure_action, False)
            form.add_error(None, "El almacén seguro del sistema no está disponible.")
            return self.render_to_response(self.get_context_data(**{context_key: form}))
        except SecretVaultError as error:
            audit_operation(failure_action, False)
            form.add_error(None, str(error))
            return self.render_to_response(self.get_context_data(**{context_key: form}))

        from django.shortcuts import redirect

        return redirect("boveda")
