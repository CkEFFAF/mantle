"""Recognise passwords, tokens and keys in text that must not hold any."""

import re

FIELDS = re.compile(
    r"""(?ix)(?<!\w)(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|authorization|"""
    r"""password|passwd|secret|token|口令|密码|密钥)["']?\s*[:=：]\s*"""
    r"""(?:"[^"\r\n]*"|'[^'\r\n]*'|(?:bearer\s+)?[^\s,;}]+)"""
)
TOKENS = re.compile(
    r"(?i)\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{16,}|"
    r"github_pat_[A-Za-z0-9_]{12,}|(?:AKIA|ASIA)[A-Z0-9]{16}|bearer\s+\S+|"
    r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"
)
PEM = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S
)
# Without spaces between words, "登录密码：" does not start a word.
_CHINESE = re.compile(r"(?:口令|密码|密钥|令牌)\s*[:=：]\s*\S")
_IN_ADDRESS = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@")
_ENVIRONMENT = re.compile(r"(?i)\b\w*(?:_key|_token|_secret|password|passwd)\s*=\s*[^\s$%<{]\S{5,}")


def holds_secret(text: str) -> bool:
    return any(
        pattern.search(text)
        for pattern in (FIELDS, TOKENS, PEM, _CHINESE, _IN_ADDRESS, _ENVIRONMENT)
    )
