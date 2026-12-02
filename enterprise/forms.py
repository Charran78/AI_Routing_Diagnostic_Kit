from django import forms

from enterprise.domain import validate_golden_jsonl
from enterprise.models import Department, RoutingPolicy, RoutingQueue, RoutingRule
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


class PolicyForm(forms.ModelForm):
    class Meta:
        model = RoutingPolicy
        fields = (
            "confidence_threshold",
            "require_human_on_pii",
            "require_human_on_medium_security",
        )
        help_texts = {
            "confidence_threshold": (
                "Valor de 0 a 100. Por debajo de este umbral el SLM local no "
                "enruta automáticamente: deriva a revisión humana o marca "
                "«cloud necesario» detenido en local."
            ),
            "require_human_on_pii": (
                "Si se activa, cualquier solicitud con PII detectada pasa a "
                "revisión humana antes de reglas o SLM. Si se desactiva, Ollama "
                "en loopback puede recibir el asunto y el cuerpo original "
                "(hasta 800 caracteres), incluida la PII; remitente y Reply-To "
                "se excluyen. La salida a cloud siempre queda bloqueada si hay PII."
            ),
            "require_human_on_medium_security": (
                "El riesgo alto y los cortes de servicio siempre escalan a "
                "revisión humana. Desactiva esta opción solo si quieres permitir "
                "que discrepancias simples de Reply-To sigan el flujo local."
            ),
        }


class DecisionForm(forms.Form):
    CHANNEL_CHOICES = (
        ("email", "Email"),
        ("llamada", "Llamada (transcripción)"),
    )
    AUTH_CHOICES = (
        ("none", "Sin señal / No aplica"),
        ("pass", "SPF / DMARC correctos (pass)"),
        ("fail", "SPF / DMARC fallidos (fail)"),
    )

    channel = forms.ChoiceField(
        label="Canal",
        choices=CHANNEL_CHOICES,
        required=False,
        initial="email",
    )
    sender = forms.CharField(
        label="Remitente / Origen",
        required=False,
        max_length=254,
        help_text="Correo electrónico o identificador de llamada (ej. llamada_entrante_07).",
    )
    reply_to = forms.CharField(
        label="Reply-To (opcional)",
        required=False,
        max_length=254,
    )
    auth_status = forms.ChoiceField(
        label="Autenticación de correo (SPF/DMARC)",
        choices=AUTH_CHOICES,
        required=False,
        initial="none",
    )
    subject = forms.CharField(label="Asunto", required=False, max_length=300)
    body = forms.CharField(
        label="Contenido / Transcripción",
        required=False,
        max_length=8000,
        widget=forms.Textarea(attrs={"rows": 5}),
    )
    use_slm = forms.BooleanField(
        label="Consultar SLM local (Ollama) si ninguna regla coincide",
        required=False,
        initial=True,
    )

    def clean_channel(self) -> str:
        return self.cleaned_data.get("channel") or "email"

    def clean_auth_status(self) -> str:
        return self.cleaned_data.get("auth_status") or "none"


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
