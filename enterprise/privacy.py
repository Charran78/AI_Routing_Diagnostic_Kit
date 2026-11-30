import re


_SENSITIVE_PATTERNS = (
    re.compile(
        r"\b[\w.-]*(password|passwd|token|authorization|access[_-]?key|"
        r"private[_-]?key|api[_-]?key|secret|client[_-]?secret)"
        r"(\s*[:=]\s*)([^\r\n,;]+)",
        re.IGNORECASE,
    ),
    re.compile(r"-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?-----END [^-]*PRIVATE KEY-----"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{16,}|"
        r"gh[pousr]_[A-Za-z0-9]{20,}|"
        r"AIza[A-Za-z0-9_-]{30,})\b"
    ),
)


def redact_sensitive_text(value: str) -> str:
    """Redact common credential formats before operational text is persisted."""
    redacted = value
    for pattern in _SENSITIVE_PATTERNS:
        if pattern.groups >= 3:
            redacted = pattern.sub(r"\1\2[REDACTADO]", redacted)
        else:
            redacted = pattern.sub("[REDACTADO]", redacted)
    return redacted
