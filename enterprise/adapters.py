from dataclasses import dataclass
import ipaddress
import json
import math
import os
from typing import Any, Protocol, cast
from urllib.parse import urlsplit

import requests

from enterprise.ports import LocalClassifierInput, LocalClassifierOutput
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


def _safe_parse_json(raw: str) -> dict[str, Any]:
    """Acepta únicamente un objeto JSON íntegro, sin reparar respuestas parciales."""
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _is_loopback_ollama_url(base_url: str) -> bool:
    """Acepta solo URLs HTTP(S) sin credenciales cuyo host sea loopback literal."""
    if not base_url or base_url != base_url.strip() or "\\" in base_url:
        return False
    if (
        any(character.isspace() for character in base_url)
        or "?" in base_url
        or "#" in base_url
    ):
        return False

    try:
        parsed = urlsplit(base_url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return False

    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.netloc.endswith(":")
        or (port is not None and port == 0)
    ):
        return False

    if hostname.casefold() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def _unavailable_output(error_reason: str) -> LocalClassifierOutput:
    return LocalClassifierOutput(
        queue_slug="escalado_humano_inmediato",
        urgency="media",
        service_outage=False,
        security_risk="ninguno",
        confidence=0,
        unavailable=True,
        error_reason=error_reason,
    )


def _parse_error_output() -> LocalClassifierOutput:
    return LocalClassifierOutput(
        queue_slug="escalado_humano_inmediato",
        urgency="media",
        service_outage=False,
        security_risk="ninguno",
        confidence=0,
        parse_error=True,
        error_reason="slm_respuesta_invalida",
    )


class OllamaLocalClassifier:
    """Adaptador de inferencia local vía Ollama con fallo seguro."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        timeout: int | None = None,
    ) -> None:
        self.base_url = (
            base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        ).rstrip("/")
        self.model = model or os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")
        self.timeout = (
            timeout
            if timeout is not None
            else int(os.getenv("OLLAMA_TIMEOUT", "60"))
        )

    def classify(self, item: LocalClassifierInput) -> LocalClassifierOutput:
        if not _is_loopback_ollama_url(self.base_url):
            return _unavailable_output("slm_url_no_valida")

        allowed_queues = list(item.allowed_queues) or ["escalado_humano_inmediato"]
        queue_options = " | ".join(f'"{slug}"' for slug in allowed_queues)
        output_schema = {
            "type": "object",
            "properties": {
                "cola_destino": {"type": "string", "enum": allowed_queues},
                "urgencia": {
                    "type": "string",
                    "enum": ["baja", "media", "alta", "critica"],
                },
                "corte_servicio": {"type": "boolean"},
                "riesgo_seguridad": {
                    "type": "string",
                    "enum": ["ninguno", "bajo", "medio", "alto"],
                },
                "confianza": {"type": "integer"},
                "resumen_corto": {"type": "string"},
            },
            "required": [
                "cola_destino",
                "urgencia",
                "corte_servicio",
                "riesgo_seguridad",
                "confianza",
                "resumen_corto",
            ],
        }
        prompt = (
            "Clasifica esta solicitud de cliente en JSON con estas 6 claves exactas:\n"
            f'- "cola_destino": {queue_options}\n'
            '- "urgencia": "baja" | "media" | "alta" | "critica"\n'
            '- "corte_servicio": true o false\n'
            '- "riesgo_seguridad": "ninguno" | "bajo" | "medio" | "alto"\n'
            '- "confianza": entero de 0 a 100\n'
            '- "resumen_corto": frase breve\n\n'
            "IMPORTANTE - NEGACIONES:\n"
            '- "No esta caido del todo" / "No se ha caido" / "No es un corte total" '
            "NO es corte_servicio.\n\n"
            "Solicitud:\n"
            f"Canal: {item.channel}\n"
            f"Asunto: {item.subject}\n"
            f"Mensaje: {item.body[:800]}\n"
        )
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "format": output_schema,
            "keep_alive": "10m",
            "options": {
                "temperature": 0.0,
                "top_k": 1,
                "top_p": 0.0,
                "num_predict": 180,
                "num_ctx": 2048,
            },
        }
        session: requests.Session | None = None
        try:
            session = requests.Session()
            session.trust_env = False
            response = session.post(
                f"{self.base_url}/api/generate",
                json=payload,
                timeout=self.timeout,
                allow_redirects=False,
            )
            response.raise_for_status()
        except (requests.RequestException, ValueError):
            return _unavailable_output("slm_local_no_disponible")
        finally:
            if session is not None:
                session.close()

        if 300 <= response.status_code < 400:
            return _unavailable_output("slm_local_no_disponible")
        try:
            data = response.json()
        except (requests.RequestException, ValueError):
            return _parse_error_output()
        if (
            not isinstance(data, dict)
            or data.get("done") is not True
            or not isinstance(data.get("response"), str)
        ):
            return _parse_error_output()

        raw_response = data["response"]
        parsed = _safe_parse_json(raw_response)
        queue_slug = parsed.get("cola_destino")
        urgency = parsed.get("urgencia")
        service_outage = parsed.get("corte_servicio")
        security_risk = parsed.get("riesgo_seguridad")
        confidence = parsed.get("confianza")
        short_summary = parsed.get("resumen_corto")
        if (
            not isinstance(queue_slug, str)
            or queue_slug not in allowed_queues
            or not isinstance(urgency, str)
            or urgency not in {"baja", "media", "alta", "critica"}
            or type(service_outage) is not bool
            or not isinstance(security_risk, str)
            or security_risk not in {"ninguno", "bajo", "medio", "alto"}
            or isinstance(confidence, bool)
            or not isinstance(confidence, int)
            or not 0 <= confidence <= 100
            or not isinstance(short_summary, str)
            or not short_summary.strip()
            or len(short_summary) > 200
        ):
            return _parse_error_output()

        return LocalClassifierOutput(
            queue_slug=queue_slug,
            urgency=urgency,
            service_outage=service_outage,
            security_risk=security_risk,
            confidence=confidence,
            short_summary=short_summary,
        )
