from django import forms

from enterprise.domain import validate_golden_jsonl
from enterprise.models import (
    Asset,
    CustomerInstallation,
    Department,
    RoutingQueue,
    RoutingRule,
    SupportCase,
)
from enterprise.privacy import redact_sensitive_text
from enterprise.vault import (
    MAX_SECRET_LENGTH,
    SECRET_SERVICES,
    InvalidSecretReference,
    validate_secret_reference,
)
from enterprise.uploads import MAX_GOLDEN_SET_BYTES


def _redact_bound_fields(form: forms.Form, *field_names: str) -> None:
    if not form.is_bound:
        return
    data = form.data.copy()
    for name in field_names:
        if name in data:
            data[name] = redact_sensitive_text(data[name])
    form.data = data


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = ("name", "slug", "description", "active")


class QueueForm(forms.ModelForm):
    class Meta:
        model = RoutingQueue
        fields = ("name", "slug", "department", "email_destination", "active")


class RuleForm(forms.ModelForm):
    class Meta:
        model = RoutingRule
        fields = ("name", "match_field", "match_value", "queue", "priority", "active")
        help_texts = {
            "match_field": (
                "«Asunto + contenido» busca en esos dos campos, no en el "
                "remitente ni en las cabeceras."
            ),
            "match_value": (
                "Escribe una o varias frases separadas por comas; se evalúan "
                "como alternativas OR literales sin distinguir mayúsculas. "
                "Los espacios alrededor y las frases vacías se ignoran."
            ),
        }


class CustomerInstallationForm(forms.ModelForm):
    class Meta:
        model = CustomerInstallation
        fields = ("customer_name", "name", "location")


class AssetForm(forms.ModelForm):
    class Meta:
        model = Asset
        fields = (
            "installation",
            "asset_tag",
            "name",
            "manufacturer_model",
            "serial_number",
            "status",
        )

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.fields["status"].choices = tuple(
            (value, label)
            for value, label in Asset.Status.choices
            if value != Asset.Status.REPLACED
        )


class SupportCaseForm(forms.ModelForm):
    class Meta:
        model = SupportCase
        fields = (
            "installation",
            "asset",
            "reporter_name",
            "reporter_email",
            "affected_name",
            "affected_email",
            "summary",
            "description",
            "occurred_at",
            "priority",
            "queue",
        )
        widgets = {
            "occurred_at": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M",
                attrs={"type": "datetime-local"},
            ),
            "description": forms.Textarea(attrs={"rows": 6}),
        }
        help_texts = {
            "occurred_at": (
                "Hora declarada por quien informa; si se indica, introduce "
                "la hora local configurada para esta aplicación."
            ),
        }

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        _redact_bound_fields(self, "summary", "description")

    def clean_summary(self) -> str:
        return redact_sensitive_text(self.cleaned_data["summary"])

    def clean_description(self) -> str:
        return redact_sensitive_text(self.cleaned_data["description"])


class SupportCaseUpdateForm(forms.Form):
    status = forms.ChoiceField(label="Estado", choices=SupportCase.Status.choices)
    priority = forms.ChoiceField(label="Prioridad", choices=SupportCase.Priority.choices)
    queue = forms.ModelChoiceField(label="Cola", queryset=RoutingQueue.objects.all())
    note = forms.CharField(
        label="Nota operativa del cambio",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        _redact_bound_fields(self, "note")

    def clean_note(self) -> str:
        return redact_sensitive_text(self.cleaned_data["note"])


class AssetInterventionForm(forms.Form):
    case = forms.ModelChoiceField(
        label="Incidencia asociada",
        queryset=SupportCase.objects.none(),
        required=False,
    )
    status = forms.ChoiceField(
        label="Nuevo estado (opcional)",
        choices=(("", "Sin cambio"),)
        + tuple(
            (value, label)
            for value, label in Asset.Status.choices
            if value != Asset.Status.REPLACED
        ),
        required=False,
    )
    note = forms.CharField(
        label="Descripción breve de la intervención",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def __init__(self, *args: object, asset: Asset, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.fields["case"].queryset = SupportCase.objects.filter(asset=asset)
        _redact_bound_fields(self, "note")

    def clean_note(self) -> str:
        return redact_sensitive_text(self.cleaned_data["note"])


class AssetReplacementForm(forms.Form):
    case = forms.ModelChoiceField(
        label="Incidencia asociada",
        queryset=SupportCase.objects.none(),
    )
    asset_tag = forms.CharField(label="Identificador del activo nuevo", max_length=100)
    name = forms.CharField(label="Nombre del activo nuevo", max_length=160)
    manufacturer_model = forms.CharField(
        label="Fabricante/modelo",
        max_length=160,
        required=False,
    )
    serial_number = forms.CharField(
        label="Número de serie",
        max_length=160,
        required=False,
    )
    note = forms.CharField(
        label="Nota operativa",
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def __init__(self, *args: object, old_asset: Asset, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.fields["case"].queryset = SupportCase.objects.filter(asset=old_asset)
        _redact_bound_fields(self, "note")

    def clean_note(self) -> str:
        return redact_sensitive_text(self.cleaned_data.get("note", ""))

    def clean_asset_tag(self) -> str:
        asset_tag = self.cleaned_data["asset_tag"]
        if Asset.objects.filter(asset_tag=asset_tag).exists():
            raise forms.ValidationError("Ya existe un activo con este identificador.")
        return asset_tag


class DecisionForm(forms.Form):
    sender = forms.EmailField(label="Remitente", required=False, max_length=254)
    subject = forms.CharField(label="Asunto", required=False, max_length=300)
    body = forms.CharField(
        label="Contenido opcional",
        required=False,
        max_length=8000,
        widget=forms.Textarea(attrs={"rows": 5}),
    )


class GoldenSetUploadForm(forms.Form):
    file = forms.FileField(label="Fichero JSONL", widget=forms.ClearableFileInput)

    def clean_file(self):
        uploaded = self.cleaned_data["file"]
        if uploaded.size > MAX_GOLDEN_SET_BYTES:
            raise forms.ValidationError("El fichero no puede superar 2 MiB.")
        try:
            content = uploaded.read().decode("utf-8")
        except UnicodeDecodeError as error:
            raise forms.ValidationError(
                "El fichero debe estar codificado en UTF-8."
            ) from error
        validation = validate_golden_jsonl(content)
        if not validation.is_valid:
            raise forms.ValidationError(list(validation.errors))
        self.cleaned_data["validation"] = validation
        return uploaded


class SecretReferenceForm(forms.Form):
    service = forms.ChoiceField(
        label="Servicio",
        choices=SECRET_SERVICES,
    )
    alias = forms.CharField(
        label="Alias",
        max_length=64,
        help_text="Solo letras, números, punto, guion y guion bajo.",
    )

    def clean(self):
        cleaned_data = super().clean()
        service = cleaned_data.get("service")
        alias = cleaned_data.get("alias")
        if service and alias:
            try:
                validate_secret_reference(service, alias)
            except InvalidSecretReference as error:
                self.add_error("alias", str(error))
        return cleaned_data


class SecretWriteForm(SecretReferenceForm):
    secret = forms.CharField(
        label="Credencial",
        max_length=MAX_SECRET_LENGTH,
        strip=False,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={"autocomplete": "new-password"},
        ),
    )

    def clean_secret(self):
        secret = self.cleaned_data["secret"]
        if not secret.strip():
            raise forms.ValidationError("La credencial no puede estar vacía.")
        return secret


class SecretDeleteForm(SecretReferenceForm):
    confirm = forms.BooleanField(
        label="Confirmo que quiero eliminar esta credencial",
        required=True,
    )
