import re
from typing import Any
from uuid import UUID

_SECRET_KEY_PATTERN = re.compile(
    r"(password|token|secret|authorization|cookie|client_secret|api_key)",
    re.IGNORECASE,
)

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def scrub_secrets(value: Any) -> Any:
    """Recursively redact sensitive keys from audit details before persistence."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _SECRET_KEY_PATTERN.search(key_str):
                cleaned[key_str] = "[REDACTED]"
            else:
                cleaned[key_str] = scrub_secrets(v)
        return cleaned
    if isinstance(value, list):
        return [scrub_secrets(item) for item in value]
    if isinstance(value, tuple):
        return [scrub_secrets(item) for item in value]
    if isinstance(value, UUID):
        return str(value)
    return value


def escape_csv_cell(value: Any) -> str:
    """Prevent CSV / Excel formula injection by prefixing risky leading characters."""
    if value is None:
        return ""
    text_val = str(value)
    if text_val and text_val[0] in _CSV_FORMULA_PREFIXES:
        return f"'{text_val}"
    return text_val
