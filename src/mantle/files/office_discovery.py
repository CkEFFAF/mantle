"""Select a same-origin Collabora action from bounded discovery responses."""

import re
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID
from xml.parsers import expat

from pydantic import AnyHttpUrl, TypeAdapter

FORMATS = frozenset({"docx", "xlsx", "pptx", "odt", "ods", "odp"})
_URL = TypeAdapter(AnyHttpUrl)
_PLACEHOLDER = re.compile(r"<[A-Za-z0-9_]+=[A-Za-z0-9_]+&>")


class InvalidDiscovery(ValueError):
    """The selected office host or its response is unusable."""


def origin(raw: str) -> str:
    # No path prefixes, credentials or URL parameters in the configured origin.
    try:
        url = _URL.validate_python(raw)
    except ValueError:
        raise InvalidDiscovery from None
    if (
        not re.fullmatch(r"[a-z0-9.-]+|\[::1\]", url.host or "")
        or url.username is not None
        or url.password is not None
        or url.path != "/"
        or url.query is not None
        or url.fragment is not None
        or url.scheme != "https"
        and url.host not in ("127.0.0.1", "localhost", "[::1]")
        or str(url).rstrip("/") != raw.removesuffix("/")
    ):
        raise InvalidDiscovery
    return str(url).removesuffix("/")


def _parse(data: bytes, extension: str = "", mode: str = "") -> tuple[set[str], dict[str, str]]:
    if not 0 < len(data) <= 512 * 1024:
        raise InvalidDiscovery
    found: set[str] = set()
    proof: dict[str, str] = {}
    path: list[str] = []
    parser = expat.ParserCreate(encoding="UTF-8")

    def reject(*args: object) -> None:
        raise InvalidDiscovery

    def start(tag: str, attrs: dict[str, str]) -> None:
        if len(path) >= 12 or len(attrs) > 32:
            raise InvalidDiscovery
        path.append(tag)
        if path == ["wopi-discovery", "proof-key"]:
            if proof or not attrs:
                raise InvalidDiscovery
            proof.update(attrs)
        if path == ["wopi-discovery", "net-zone", "app", "action"] and (
            attrs.get("ext") == extension and attrs.get("name") == mode
        ):
            found.add(attrs.get("urlsrc", ""))

    def end(tag: str) -> None:
        path.pop()

    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(data, True)
    except expat.ExpatError:
        raise InvalidDiscovery from None
    return found, proof


def proof_attributes(data: bytes) -> dict[str, str]:
    return _parse(data)[1]


def action_url(
    data: bytes,
    editor: str,
    public: str,
    file: UUID,
    extension: str,
    mode: Literal["view", "edit"],
) -> str:
    editor = origin(editor)
    public = origin(public)
    if (urlsplit(editor).hostname or "").rstrip(".") == (urlsplit(public).hostname or "").rstrip(
        "."
    ) or mode not in ("view", "edit"):
        raise InvalidDiscovery
    if extension.lower() not in FORMATS:
        raise InvalidDiscovery
    urls, _ = _parse(data, extension.lower(), mode)
    if len(urls) != 1:
        raise InvalidDiscovery
    raw = _PLACEHOLDER.sub("", urls.pop())
    if (
        not raw.startswith(editor + "/")
        or "\\" in raw
        or "<" in raw
        or ">" in raw
        or not raw.isascii()
        or not raw.isprintable()
        or len(raw) > 4096
    ):
        raise InvalidDiscovery
    parts = urlsplit(raw)
    if parts.fragment or not re.fullmatch(r"/browser/[a-zA-Z0-9_.-]+/cool\.html", parts.path):
        raise InvalidDiscovery
    if ".." in parts.path:
        raise InvalidDiscovery
    # Never forward authentication data or an alternate WOPISrc from discovery.
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    if any(name.lower() in {"wopisrc", "access_token", "access_token_ttl"} for name, _ in pairs):
        raise InvalidDiscovery
    pairs.append(("WOPISrc", f"{public}/wopi/files/{file}"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), ""))
