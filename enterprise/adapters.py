from dataclasses import dataclass
import math
from typing import Protocol, cast

from enterprise.vault import VaultUnavailableError


SAFE_KEYRING_BACKENDS = {
    ("keyring.backends.Windows", "WinVaultKeyring"),
    ("keyring.backends.macOS", "Keyring"),
    ("keyring.backends.SecretService", "Keyring"),
}
KEYRING_SERVICE_PREFIX = "ai-routing-enterprise"


class _KeyringBackend(Protocol):
    priority: int | float

    def get_password(self, service: str, username: str) -> str | None: ...

    def set_password(self, service: str, username: str, password: str) -> None: ...

    def delete_password(self, service: str, username: str) -> None: ...


@dataclass(frozen=True)
class InferenceInput:
    subject: str
    body: str


@dataclass(frozen=True)
class InferenceResult:
    category: str
    confidence: int


class InferenceProvider(Protocol):
    def classify(self, item: InferenceInput) -> InferenceResult: ...


@dataclass(frozen=True)
class MailEnvelope:
    recipient: str
    subject: str
    body: str


class MailDispatcher(Protocol):
    def dispatch(self, message: MailEnvelope) -> str: ...


class DispatchDisabledError(RuntimeError):
    """Señala que esta fase no permite entregar mensajes a ningún destino."""


class KeyringSecretVault:
    """Keyring adapter restricted to supported native OS credential stores."""

    def __init__(self, backend: object | None = None) -> None:
        self._injected_backend = backend

    def _secure_backend(self) -> _KeyringBackend:
        try:
            if self._injected_backend is None:
                import keyring

                backend = keyring.get_keyring()
            else:
                backend = self._injected_backend
            backend_type = type(backend)
            priority = getattr(backend, "priority", None)
            if (
                (backend_type.__module__, backend_type.__name__)
                not in SAFE_KEYRING_BACKENDS
                or isinstance(priority, bool)
                or not isinstance(priority, (int, float))
                or not math.isfinite(priority)
                or priority <= 0
            ):
                raise VaultUnavailableError(
                    "No hay un almacén seguro del sistema disponible."
                )
            return cast(_KeyringBackend, backend)
        except VaultUnavailableError:
            raise
        except Exception:
            raise VaultUnavailableError(
                "No hay un almacén seguro del sistema disponible."
            ) from None

    @staticmethod
    def _service_name(service: str) -> str:
        return f"{KEYRING_SERVICE_PREFIX}/{service}"

    def get_secret(self, service: str, alias: str) -> str | None:
        backend = self._secure_backend()
        try:
            return backend.get_password(self._service_name(service), alias)
        except Exception:
            raise VaultUnavailableError(
                "No se pudo consultar el almacén seguro del sistema."
            ) from None

    def set_secret(self, service: str, alias: str, secret: str) -> None:
        backend = self._secure_backend()
        try:
            backend.set_password(self._service_name(service), alias, secret)
        except Exception:
            raise VaultUnavailableError(
                "No se pudo guardar la credencial en el almacén seguro del sistema."
            ) from None

    def delete_secret(self, service: str, alias: str) -> bool:
        backend = self._secure_backend()
        try:
            if backend.get_password(self._service_name(service), alias) is None:
                return False
            backend.delete_password(self._service_name(service), alias)
            return True
        except Exception:
            raise VaultUnavailableError(
                "No se pudo eliminar la credencial del almacén seguro del sistema."
            ) from None
