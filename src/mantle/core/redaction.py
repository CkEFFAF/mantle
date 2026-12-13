"""Shared vocabulary for identifying and removing credentials and private input."""

import re

_SENSITIVE_COMPONENTS = (
    "password|token|secret|cookie|authorization|otp|code|credential|pepper|key|csrf|body"
)
_SENSITIVE_NAME = rf"(?:[\w-]+[_-])?(?:{_SENSITIVE_COMPONENTS})(?:[_-][\w-]+)?"
_FIELD_ASSIGNMENT = re.compile(r"(?<![\w-])(?P<key>[\w-]+)['\"]?\s*[:=]\s*")
_FIELD_VALUE = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|[^\r\n]+")
_NAME = re.compile(_SENSITIVE_NAME, re.IGNORECASE)
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_CREDENTIAL = re.compile(r"(?i)\b(?:mtl_(?:pat|enroll|hook)_[a-z0-9_-]+|Bearer\s+[a-z0-9_.~+/=-]+)")
_BENIGN_FIELDS = frozenset(
    {"status_code", "error_code", "http_code", "exit_code", "code_path", "token_count", "tokens"}
)


def is_sensitive_field(name: str) -> bool:
    normalized = _CAMEL_BOUNDARY.sub("_", name).replace("-", "_").casefold()
    return normalized not in _BENIGN_FIELDS and _NAME.fullmatch(normalized) is not None


def redact_text(message: str) -> str:
    chunks: list[str] = []
    cursor = 0
    for match in _FIELD_ASSIGNMENT.finditer(message):
        if match.start() < cursor or not is_sensitive_field(match["key"]):
            continue
        chunks.extend((message[cursor : match.end()], "[REDACTED]"))
        # Unquoted values may contain punctuation, so redact the whole remainder of that line.
        value = _FIELD_VALUE.match(message, match.end())
        cursor = value.end() if value is not None else match.end()
    chunks.append(message[cursor:])
    return _CREDENTIAL.sub("[REDACTED]", "".join(chunks))
