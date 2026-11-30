from django import forms

from enterprise.domain import validate_golden_jsonl
from enterprise.models import Department, RoutingQueue, RoutingRule
from enterprise.vault import (
    MAX_SECRET_LENGTH,
    SECRET_SERVICES,
    InvalidSecretReference,
    validate_secret_reference,
)
from enterprise.uploads import MAX_GOLDEN_SET_BYTES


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
