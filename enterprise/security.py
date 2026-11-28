from django.http import HttpRequest
from django.views.debug import SafeExceptionReporterFilter


class StrictExceptionReporterFilter(SafeExceptionReporterFilter):
    """Applies sensitive-field redaction in debug and production error reports."""

    def is_active(self, request: HttpRequest | None) -> bool:
        return True
