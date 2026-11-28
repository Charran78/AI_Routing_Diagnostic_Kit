from typing import Protocol


class SecretVault(Protocol):
    """Port for storing credentials outside the application database."""

    def get_secret(self, service: str, alias: str) -> str | None: ...

    def set_secret(self, service: str, alias: str, secret: str) -> None: ...

    def delete_secret(self, service: str, alias: str) -> bool: ...
