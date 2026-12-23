"""Which stored files a browser may show in place, and how they are kept away from the page."""

# What a browser may show in place. Anything else, HTML included, only downloads.
_SHOWN = {
    "avif": "image/avif",
    "bmp": "image/bmp",
    "gif": "image/gif",
    "ico": "image/x-icon",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "png": "image/png",
    "svg": "image/svg+xml",
    "webp": "image/webp",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "wav": "audio/wav",
    "m4v": "video/mp4",
    "mov": "video/quicktime",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "pdf": "application/pdf",
}


def shown_type(name: str) -> str | None:
    return _SHOWN.get(name.rpartition(".")[2].casefold())


def shown_policy(shown: str | None) -> str:
    # The browser's PDF viewer does not run inside a sandbox; it never runs the page's origin.
    policy = "default-src 'none'; frame-ancestors 'self'"
    if shown != "application/pdf":
        policy += "; style-src 'unsafe-inline'; sandbox"
    return policy
