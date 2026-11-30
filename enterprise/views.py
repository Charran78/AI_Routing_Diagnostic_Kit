from typing import Protocol, cast
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db import transaction
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseRedirect,
)
from django.urls import reverse, reverse_lazy
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.debug import sensitive_variables
from django.views.generic import (
    CreateView,
    DetailView,
    FormView,
    ListView,
    TemplateView,
    UpdateView,
)

from enterprise.adapters import KeyringSecretVault
from enterprise.domain import (
    MatchField,
    QueueSpec,
    RoutingRequest,
    RuleSpec,
    evaluate_rules,
)
from enterprise.forms import (
    AssetForm,
    AssetInterventionForm,
    AssetReplacementForm,
    CustomerInstallationForm,
    DecisionForm,
    DepartmentForm,
    GoldenSetUploadForm,
    QueueForm,
    RuleForm,
    SecretDeleteForm,
    SecretReferenceForm,
    SecretWriteForm,
    SupportCaseForm,
    SupportCaseUpdateForm,
)
from enterprise.models import (
    Asset,
    AuditEvent,
    CustomerInstallation,
    Department,
    DjangoAuditRepository,
    RoutingQueue,
    RoutingRule,
    SupportCase,
)
from enterprise.services import (
    configuration_fingerprint,
    open_support_case,
    record_asset_intervention,
    record_audit,
    register_asset,
    replace_asset,
    update_support_case,
)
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
            }
        )
        if self.request.user.has_perm("enterprise.view_support_data") or (
            self.request.user.has_perm("enterprise.manage_support_data")
        ):
            context.update(
                {
                    "installation_count": CustomerInstallation.objects.count(),
                    "asset_count": Asset.objects.count(),
                    "case_count": SupportCase.objects.count(),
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


class DecisionView(LoginRequiredMixin, FormView):
    template_name = "enterprise/decision.html"
    form_class = DecisionForm

    def form_valid(self, form: DecisionForm) -> HttpResponse:
        queues = list(
            RoutingQueue.objects.filter(active=True).select_related("department")
        )
        rules = list(RoutingRule.objects.filter(active=True).select_related("queue"))
        decision = evaluate_rules(
            RoutingRequest(
                subject=form.cleaned_data["subject"],
                sender=form.cleaned_data["sender"],
                body=form.cleaned_data["body"],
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
                )
                for queue in queues
            ],
        )
        target = next(
            (queue for queue in queues if queue.pk == decision.queue_id),
            None,
        )
        decision_configuration = {}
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
                "configuration_fingerprint": configuration_fingerprint(
                    decision_configuration,
                    settings.SECRET_KEY,
                ),
            },
        )
        return self.render_to_response(
            self.get_context_data(form=form, decision=decision, target=target)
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


class SupportReadMixin(LoginRequiredMixin, PermissionRequiredMixin):
    permission_required = "enterprise.view_support_data"

    def has_permission(self) -> bool:
        return super().has_permission() or self.request.user.has_perm(
            "enterprise.manage_support_data"
        )


class SupportManageMixin(LoginRequiredMixin, PermissionRequiredMixin):
    permission_required = "enterprise.manage_support_data"

    @method_decorator(sensitive_post_parameters())
    def dispatch(
        self,
        request: HttpRequest,
        *args: object,
        **kwargs: object,
    ) -> HttpResponse:
        return super().dispatch(request, *args, **kwargs)


class SupportCreateView(SupportManageMixin, CreateView):
    audit_object_type = ""
    success_url = reverse_lazy("inicio")

    def form_valid(self, form: object) -> HttpResponse:
        with transaction.atomic():
            response = super().form_valid(form)
            record_audit(
                DjangoAuditRepository(),
                actor=_audit_actor(self.request.user),
                action="crear",
                object_type=self.audit_object_type,
                object_id=str(self.object.pk),
            )
        messages.success(self.request, "Registro guardado.")
        return response


class InstallationListView(SupportReadMixin, ListView):
    model = CustomerInstallation
    template_name = "enterprise/support_installations.html"
    context_object_name = "installations"


class InstallationDetailView(SupportReadMixin, DetailView):
    model = CustomerInstallation
    template_name = "enterprise/support_installation_detail.html"
    context_object_name = "installation"

    def get_queryset(self):
        return CustomerInstallation.objects.prefetch_related("assets", "cases")


class InstallationCreateView(SupportCreateView):
    model = CustomerInstallation
    form_class = CustomerInstallationForm
    template_name = "enterprise/support_form.html"
    audit_object_type = "instalación"
    success_url = reverse_lazy("instalaciones")

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Añadir instalación"
        context["cancel_url"] = self.success_url
        return context


class AssetListView(SupportReadMixin, ListView):
    model = Asset
    template_name = "enterprise/support_assets.html"
    context_object_name = "assets"
    queryset = Asset.objects.select_related("installation")


class AssetDetailView(SupportReadMixin, DetailView):
    model = Asset
    template_name = "enterprise/support_asset_detail.html"
    context_object_name = "asset"

    def get_queryset(self):
        return Asset.objects.select_related("installation").prefetch_related(
            "timeline__case",
            "timeline__related_asset",
        )


class AssetCreateView(SupportCreateView):
    model = Asset
    form_class = AssetForm
    template_name = "enterprise/support_form.html"
    audit_object_type = "activo"
    success_url = reverse_lazy("activos")

    def form_valid(self, form: AssetForm) -> HttpResponse:
        self.object = register_asset(
            asset=form.save(commit=False),
            actor=_audit_actor(self.request.user),
        )
        messages.success(self.request, "Activo registrado.")
        return HttpResponseRedirect(self.get_success_url())

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Añadir activo"
        context["cancel_url"] = self.success_url
        return context


class SupportCaseListView(SupportReadMixin, ListView):
    model = SupportCase
    template_name = "enterprise/support_cases.html"
    context_object_name = "cases"
    queryset = SupportCase.objects.select_related(
        "installation",
        "asset",
        "queue",
    )


class SupportCaseDetailView(SupportReadMixin, DetailView):
    model = SupportCase
    template_name = "enterprise/support_case_detail.html"
    context_object_name = "case"

    def get_queryset(self):
        return SupportCase.objects.select_related(
            "installation",
            "asset",
            "queue",
        ).prefetch_related("timeline")


class SupportCaseCreateView(SupportManageMixin, CreateView):
    model = SupportCase
    form_class = SupportCaseForm
    template_name = "enterprise/support_form.html"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Abrir incidencia"
        context["cancel_url"] = reverse_lazy("incidencias")
        return context

    def form_valid(self, form: SupportCaseForm) -> HttpResponse:
        self.object = open_support_case(
            case=form.save(commit=False),
            actor=_audit_actor(self.request.user),
        )
        messages.success(self.request, "Incidencia registrada.")
        return HttpResponseRedirect(
            reverse("incidencia_detalle", kwargs={"pk": self.object.pk})
        )


class SupportCaseUpdateView(SupportManageMixin, FormView):
    form_class = SupportCaseUpdateForm
    template_name = "enterprise/support_form.html"

    def get_case(self) -> SupportCase:
        return SupportCase.objects.select_related("queue").get(pk=self.kwargs["pk"])

    def get_initial(self) -> dict[str, object]:
        case = self.get_case()
        return {
            "status": case.status,
            "priority": case.priority,
            "queue": case.queue_id,
        }

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context["page_title"] = f"Actualizar incidencia INC-{self.kwargs['pk']}"
        context["cancel_url"] = reverse(
            "incidencia_detalle",
            kwargs={"pk": self.kwargs["pk"]},
        )
        return context

    def form_valid(self, form: SupportCaseUpdateForm) -> HttpResponse:
        case = update_support_case(
            case_id=self.kwargs["pk"],
            status=form.cleaned_data["status"],
            priority=form.cleaned_data["priority"],
            queue=form.cleaned_data["queue"],
            note=form.cleaned_data["note"],
            actor=_audit_actor(self.request.user),
        )
        messages.success(self.request, "Incidencia actualizada.")
        return HttpResponseRedirect(
            reverse("incidencia_detalle", kwargs={"pk": case.pk})
        )


class AssetInterventionView(SupportManageMixin, FormView):
    form_class = AssetInterventionForm
    template_name = "enterprise/support_form.html"

    def get_asset(self) -> Asset:
        return Asset.objects.get(pk=self.kwargs["pk"])

    def get_form_kwargs(self) -> dict[str, object]:
        kwargs = super().get_form_kwargs()
        kwargs["asset"] = self.get_asset()
        return kwargs

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context["page_title"] = f"Registrar intervención · {self.get_asset().asset_tag}"
        context["cancel_url"] = reverse("activo_detalle", kwargs={"pk": self.kwargs["pk"]})
        return context

    def form_valid(self, form: AssetInterventionForm) -> HttpResponse:
        asset = record_asset_intervention(
            asset_id=self.kwargs["pk"],
            case_id=form.cleaned_data["case"].pk
            if form.cleaned_data["case"]
            else None,
            status=form.cleaned_data["status"],
            note=form.cleaned_data["note"],
            actor=_audit_actor(self.request.user),
        )
        messages.success(self.request, "Intervención registrada.")
        return HttpResponseRedirect(
            reverse("activo_detalle", kwargs={"pk": asset.pk})
        )


class AssetReplacementView(SupportManageMixin, FormView):
    form_class = AssetReplacementForm
    template_name = "enterprise/support_form.html"

    def get_old_asset(self) -> Asset:
        return Asset.objects.get(pk=self.kwargs["pk"])

    def get_form_kwargs(self) -> dict[str, object]:
        kwargs = super().get_form_kwargs()
        kwargs["old_asset"] = self.get_old_asset()
        return kwargs

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context["page_title"] = f"Sustituir activo · {self.get_old_asset().asset_tag}"
        context["cancel_url"] = reverse("activo_detalle", kwargs={"pk": self.kwargs["pk"]})
        return context

    def form_valid(self, form: AssetReplacementForm) -> HttpResponse:
        replacement = replace_asset(
            old_asset_id=self.kwargs["pk"],
            case_id=form.cleaned_data["case"].pk,
            asset_tag=form.cleaned_data["asset_tag"],
            name=form.cleaned_data["name"],
            manufacturer_model=form.cleaned_data["manufacturer_model"],
            serial_number=form.cleaned_data["serial_number"],
            note=form.cleaned_data["note"],
            actor=_audit_actor(self.request.user),
        )
        messages.success(self.request, "Sustitución registrada.")
        return HttpResponseRedirect(
            reverse(
                "activo_detalle",
                kwargs={"pk": replacement.old_asset_id},
            )
        )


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
