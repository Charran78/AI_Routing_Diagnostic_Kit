from dataclasses import dataclass
from typing import Protocol


class SecretVault(Protocol):
    """Port for storing credentials outside the application database."""

    def get_secret(self, service: str, alias: str) -> str | None: ...

    def set_secret(self, service: str, alias: str, secret: str) -> None: ...

    def delete_secret(self, service: str, alias: str) -> bool: ...


@dataclass(frozen=True)
class LocalClassifierInput:
    channel: str
    subject: str
    body: str
    allowed_queues: tuple[str, ...]


@dataclass(frozen=True)
class LocalClassifierOutput:
    queue_slug: str
    urgency: str
    service_outage: bool
    security_risk: str
    confidence: int
    short_summary: str = ""
    parse_error: bool = False
    unavailable: bool = False
    error_reason: str = ""


class LocalClassifierPort(Protocol):
    """Port for local SLM classification without leaking transport details."""

    def classify(self, item: LocalClassifierInput) -> LocalClassifierOutput: ...
