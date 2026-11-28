import re

from enterprise.ports import SecretVault


SECRET_SERVICES = (
    ("groq", "Groq (API cloud)"),
    ("openrouter", "OpenRouter (API cloud)"),
    ("ollama_cloud", "Ollama Cloud (API)"),
    ("gmail_oauth", "Gmail (OAuth, credencial)"),
    ("microsoft_graph", "Microsoft 365 (OAuth, credencial)"),
    ("openai", "OpenAI (API)"),
    ("anthropic", "Anthropic (API)"),
    ("azure_openai", "Azure OpenAI (API)"),
    ("google_gemini", "Google Gemini (API)"),
    ("enterprise_service", "Servicio empresarial (contraseña)"),
)
ALLOWED_SECRET_SERVICES = frozenset(service for service, _ in SECRET_SERVICES)
MAX_SECRET_LENGTH = 4096
MAX_ALIAS_LENGTH = 64
_ALIAS_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


class SecretVaultError(Exception):
    """Base exception with messages safe to show to an operator."""


class InvalidSecretReference(SecretVaultError):
    """Raised when a secret service or alias is not allowed."""


class VaultUnavailableError(SecretVaultError):
    """Raised when no secure operating-system vault is available."""


def validate_secret_reference(service: str, alias: str) -> None:
    if not isinstance(service, str) or service not in ALLOWED_SECRET_SERVICES:
        raise InvalidSecretReference("El servicio seleccionado no está permitido.")
    if (
        not isinstance(alias, str)
        or len(alias) > MAX_ALIAS_LENGTH
        or _ALIAS_PATTERN.fullmatch(alias) is None
    ):
        raise InvalidSecretReference("El alias no tiene un formato válido.")


class SecretVaultService:
    """Validates references and exposes status without returning secret values."""

    def __init__(self, vault: SecretVault) -> None:
        self._vault = vault

    def set_secret(self, service: str, alias: str, secret: str) -> None:
        validate_secret_reference(service, alias)
        if not isinstance(secret, str) or not secret.strip():
            raise InvalidSecretReference("La credencial no puede estar vacía.")
        if len(secret) > MAX_SECRET_LENGTH:
            raise InvalidSecretReference(
                f"La credencial no puede superar {MAX_SECRET_LENGTH} caracteres."
            )
        self._vault.set_secret(service, alias, secret)

    def is_configured(self, service: str, alias: str) -> bool:
        validate_secret_reference(service, alias)
        secret = self._vault.get_secret(service, alias)
        return secret is not None and secret != ""

    def delete_secret(self, service: str, alias: str) -> bool:
        validate_secret_reference(service, alias)
        return self._vault.delete_secret(service, alias)
